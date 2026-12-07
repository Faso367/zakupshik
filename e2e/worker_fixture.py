"""Private T02 source pages and runner for the production collection code."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

import sqlalchemy as sa

from goulash.application.import_catalog import Page, persist_import
from goulash.bootstrap import create_db_engine, create_session_factory
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.sources.http import HttpClient
from goulash.infrastructure.sources.pilot import PILOT_BINDINGS, TorgMukaAdapter
from goulash.infrastructure.sources.productcenter import SPEC as DIRECTORY_SPEC, ProductCenter
from goulash.worker import PRODUCTCENTER_SEED, Worker


HOME, DOCUMENTS = (binding.url for _, binding in PILOT_BINDINGS[:2])
DIRECTORY = PRODUCTCENTER_SEED
OLD = "https://productcenter.ru/producers/61001/old"
DUPLICATE = "https://productcenter.ru/producers/61002/duplicate"
NEW = "https://productcenter.ru/producers/61003/new"
KNOWN_NAME = "ТоргМука"
OLD_NAME = "ТоргМука из каталога"
NEW_NAME = "Новая контрольная компания"
FLOUR = "Мука пшеничная"
SUGAR = "Сахар-песок"
INN = "1234567894"  # Synthetic with a valid check digit.
OBSERVED = datetime(2020, 12, 3, 8, tzinfo=UTC)


def home_page(minimum: int) -> str:
    return f"""<meta name="description" content="Пшеничная мука от {minimum} кг">
    <p>Пшеничная мука всех сортов</p>
    <p>Поставки муки в Екатеринбурге и области</p>
    <p>Доставка в любую точку города и области</p>
    <footer>© ООО «ТоргМука»</footer>"""


def documents_page() -> str:
    return """<p>Мы — ТоргМука</p><p>Пшеничная мука для профессионалов</p>
    <p>ГОСТ, сертификаты</p>"""


def directory_card(url: str, item_type: int, name: str) -> str:
    path = urlsplit(url).path
    _, _, item_id, _ = path.split("/")
    kind = "firm" if item_type == 1 else "product"
    return f"""<div class="card_item {kind}"><div class="ci_main">
      <div class="text"><a class="link" href="{path}">{escape(name)}</a></div>
      <span data-item-type="{item_type}" data-item-id="{item_id}"></span>
    </div></div>"""


def directory_page() -> str:
    return f"""<div id="center"><div class="cards">
      {directory_card(DUPLICATE, 1, KNOWN_NAME)}
      {directory_card(NEW, 1, NEW_NAME)}
    </div></div>"""


def profile_page(url: str, name: str, product_name: str, inn: str | None = None) -> str:
    profile_id = urlsplit(url).path.split("/")[2]
    product = directory_card(f"https://productcenter.ru/products/{profile_id}/flour", 2, product_name)
    identity = f'<table class="company_data"><tr><td>ИНН</td><td>{inn}</td></tr></table>' if inn else ""
    return f"""<head><link rel="canonical" href="{url}"></head>
      <ul class="crumbs_list" itemscope>
        <li><div><a itemprop="item" href="/producers/catalog-produkty-pitaniia-45">Продукты питания</a></div></li>
        <li><div><a itemprop="item" href="/producers/catalog-muka">Мука</a></div></li>
      </ul>
      <div class="content"><div class="space"><div class="item_view firm">
        <div class="iv_head">
          <div class="iv_content"><h1>{escape(name)}</h1></div>
          <div class="iv_main_block"><span data-item-type="1" data-item-id="{profile_id}"></span></div>
        </div>
        <div class="iv_bottom"><div class="iv_side"><div class="iv_side_block">
          <div class="firm_products">{product}</div>
        </div></div></div>
        <div class="tc_contacts">{identity}</div>
      </div></div></div>"""


@dataclass
class ControlledSource:
    routes: dict[str, tuple[int, str]] = field(default_factory=dict)
    hits: list[str] = field(default_factory=list)
    paused: dict[str, tuple[Event, Event]] = field(default_factory=dict)

    def page(self, url: str, html: str = "", *, status: int = 200) -> None:
        self.routes[url] = status, html

    @contextmanager
    def hold(self, url: str):
        reached, release = self.paused[url] = (Event(), Event())
        try:
            yield reached
        finally:
            release.set()
            self.paused.pop(url)

    @contextmanager
    def serve(self, monkeypatch):
        source = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = f'https://{self.headers["Host"]}{self.path}'
                if self.path == "/robots.txt":
                    status, payload = 200, "User-agent: *\nAllow: /\n"
                    content_type = "text/plain"
                else:
                    source.hits.append(url)
                    if waiting := source.paused.get(url):
                        reached, release = waiting
                        reached.set()
                        if not release.wait(8):
                            self.send_error(504)
                            return
                    status, payload = source.routes.get(url, (404, ""))
                    content_type = "text/html"
                content = payload.encode()
                self.send_response(status)
                self.send_header("Content-Type", f"{content_type}; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            def exchange(_client, host, path, deadline, limit):
                # Only the wire exchange is redirected. The source URL, robots,
                # request budgets, parsers and worker retain their normal paths.
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=max(.1, deadline - monotonic()))
                try:
                    connection.request("GET", path, headers={"Host": host})
                    with connection.getresponse() as response:
                        body = response.read(limit + 1)
                        assert len(body) <= limit
                        return response.status, response.headers, body
                finally:
                    connection.close()

            monkeypatch.setattr(HttpClient, "_exchange", exchange)
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                yield self
            finally:
                server.shutdown()
                thread.join(timeout=10)


@dataclass(frozen=True)
class WorkerCatalog:
    known_id: UUID
    flour_offer_id: UUID
    old_id: UUID | None


class WorkerStand:
    def __init__(self, database_url, monkeypatch):
        monkeypatch.setenv("GOULASH_DATABASE_URL", database_url)
        monkeypatch.setenv("GOULASH_PRODUCTCENTER_SEEDS", DIRECTORY)
        self.engine = create_db_engine(database_url)
        self.sessions = create_session_factory(self.engine)
        self.worker = Worker(self.sessions, productcenter_seeds=(DIRECTORY,))
        self.stop = Event()
        self.thread = Thread(target=self.worker.run_forever, args=(self.stop,), daemon=True)

    def seed(self, demo_data: dict, *, weekly: bool = False) -> WorkerCatalog:
        with self.sessions.begin() as session:
            # The frozen A/B/C records belong to the buyer test fixture. They
            # remain readable, but the worker must only collect the T02 sources.
            session.execute(sa.update(db.Source).where(db.Source.code == "e2e").values(crawl_mode="disabled"))
            adapter = TorgMukaAdapter()
            imported = []
            for (spec, binding), html in zip(PILOT_BINDINGS[:2], (home_page(500), documents_page()), strict=True):
                snapshot = adapter.parse(binding, Page(binding.url, html.encode(), OBSERVED))
                imported.append(persist_import(SourceStore(session, spec), snapshot))
            primary, secondary = imported
            assert primary.offer_id == secondary.offer_id
            old_id = None
            if weekly:
                session.add(db.CompanyIdentifier(kind="inn", value=INN, company_id=primary.company_id))
                sugar = db.SupplierProduct(company_id=primary.company_id, name=SUGAR)
                sugar_category = UUID(demo_data["products"]["a_sugar"]["category_id"])
                session.add(db.Offer(supplier_product=sugar, category_id=sugar_category))
                directory = ProductCenter()
                old_profile = Page(OLD, archived_profile().encode(), OBSERVED)
                binding = directory.binding_for_profile(old_profile)
                old = persist_import(SourceStore(session, DIRECTORY_SPEC), directory.parse(binding, old_profile))
                old_id = old.company_id
            return WorkerCatalog(primary.company_id, primary.offer_id, old_id)

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=25)
            assert not self.thread.is_alive(), "The private collection worker did not stop"
        self.engine.dispose()


def archived_profile() -> str:
    return profile_page(OLD, OLD_NAME, "Мука из архивной карточки")
