"""The production discovery adapter shares its bounded HTTP responses with the import."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from email.message import Message

import sqlalchemy as sa

from goulash.application.import_catalog import Page, SourceError
from goulash.application.refresh import JobState
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres.catalog_models import Company, SourceBinding
from goulash.infrastructure.postgres.jobs_models import RefreshJob, WeeklyDiscoverySource
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns, configure_discovery
from goulash.infrastructure.sources.productcenter import HOST, SPEC
from goulash.worker import Worker, _default_client

FOOD = "catalog-produkty-pitaniia-45"


def _listing(ids):
    cards = "".join(
        f'''<div class="card_item firm"><div class="ci_main">
        <span data-item-type="1" data-item-id="{id}"></span>
        <div class="text"><a class="link" href="/producers/{id}/listed">Компания {id}</a></div>
        </div></div>'''
        for id in ids
    )
    return f'<div id="center"><div class="cards">{cards}</div></div>'


def _profile(id, path):
    return f'''
        <head><link rel="canonical" href="{path}"></head>
        <div class="crumbs_list" itemscope><li><div>
          <a itemprop="item" href="/producers/{FOOD}">Продукты питания</a>
        </div></li></div>
        <div class="content"><div class="space"><div class="item_view firm">
          <div class="iv_head">
            <div class="iv_content"><h1>Поставщик {id}</h1></div>
            <div class="iv_main_block"><span data-item-type="1" data-item-id="{id}"></span></div>
          </div>
          <div class="iv_bottom"><div class="iv_side"><div class="iv_side_block"><div class="firm_products">
            <div class="card_item product"><div class="ci_main">
              <span data-item-type="2" data-item-id="{id}"></span>
              <div class="text"><a class="link" href="/products/{id}/flour">Мука</a></div>
            </div></div>
          </div></div></div></div>
        </div></div></div>
    '''


def test_productcenter_scans_more_than_100_profiles_with_default_bounded_client(test_engine):
    sessions = create_session_factory(test_engine)
    seeds = [f"/producers/r-test-{region}/{FOOD}" for region in range(1, 4)]
    routes = {
        "/robots.txt": (200, "User-agent: *\nAllow: /"),
        **{seed: (200, _listing(range(101 + index * 48, 149 + index * 48)))
           for index, seed in enumerate(seeds)},
    }
    for id in range(101, 245):
        routes[f"/producers/{id}/listed"] = (200, _profile(id, f"/producers/{id}/canonical"))
    routes["/producers/101/listed"] = (302, "/producers/101/redirected")
    routes["/producers/101/redirected"] = (200, _profile(101, "/producers/101/canonical"))
    routes["/producers/102/listed"] = (503, "")
    hits = Counter()

    def fixture_exchange(host, path, deadline, limit):
        assert host == HOST
        hits[path] += 1
        status, content = routes[path]
        headers = Message()
        headers["Content-Type"] = "text/html; charset=utf-8"
        if status == 302:
            headers["Location"] = content
            content = ""
        return status, headers, content.encode()

    def client_factory(source):
        client = _default_client(source)
        client.min_interval = 0
        client._exchange = fixture_exchange
        return client

    urls = tuple(f"https://{HOST}{seed}" for seed in seeds)
    with sessions.begin() as session:
        configure_discovery(session, SPEC, urls[0])
        run_id = PostgresWeeklyRuns(session).start().id

    worker = Worker(sessions, client_factory=client_factory, productcenter_seeds=urls)
    assert worker.run_once()
    with sessions() as session:
        run = PostgresWeeklyRuns(session).get(run_id)
        assert run.state == JobState.PARTIAL
        assert run.summary["new_companies"] == 143
        assert run.summary["source_errors"][0]["url"] == f"https://{HOST}/producers/102/listed"
        assert session.scalar(sa.select(sa.func.count()).select_from(Company)) == 143
        assert session.scalar(sa.select(SourceBinding.current_url).where(
            SourceBinding.current_url == f"https://{HOST}/producers/101/canonical",
        )) is not None
    assert sum(hits.values()) == 1 + 3 + 144 + 1
    assert hits["/robots.txt"] == 1
    assert hits["/producers/101/canonical"] == 0
    assert max(hits.values()) == 1


def test_changed_seeds_and_partial_429_resume_without_losing_imports(test_engine):
    sessions = create_session_factory(test_engine)
    base = f"https://{HOST}"
    seeds = tuple(f"{base}/producers/r-test-{i}/{FOOD}" for i in range(1, 7))
    old = f"{base}/producers/r-old-9/{FOOD}"
    calls = Counter()

    class Pages:
        def fetch(self, url):
            calls[url] += 1
            if url == seeds[1] and calls[url] == 1:
                raise SourceError("http_status", "Rate limited", http_status=429, retry_after=timedelta(seconds=120))
            if url in seeds:
                body = _listing([101, 107] if url == seeds[0] else [101 + seeds.index(url)])
            else:
                producer = int(url.split("/")[-2])
                body = _profile(producer, f"/producers/{producer}/canonical")
                if producer == 107:
                    body = body.replace("Поставщик 107", "Поставщик 101")
            return Page(url, body.encode(), datetime.now(UTC))

    with sessions.begin() as session:
        configure_discovery(session, SPEC, old)
        configure_discovery(session, SPEC, seeds[0])
        assert session.scalar(sa.select(WeeklyDiscoverySource.url)) == seeds[0]
        run_id = PostgresWeeklyRuns(session).start().id
    worker = Worker(sessions, productcenter_seeds=seeds, client_factory=lambda _: Pages())
    assert worker.run_once()
    assert not worker.run_once()
    assert calls[seeds[2]] == 0
    with sessions.begin() as session:
        job = session.scalars(sa.select(RefreshJob)).one()
        assert job.state == JobState.QUEUED
        assert job.available_at >= job.started_at + timedelta(seconds=120)
        assert session.scalar(sa.select(sa.func.count()).select_from(Company)) == 1
        job.available_at = sa.func.clock_timestamp()
    assert worker.run_once()
    with sessions() as session:
        run = PostgresWeeklyRuns(session).get(run_id)
        assert run.state == JobState.SUCCEEDED and run.summary["source_errors"] == []
        assert run.summary["new_companies"] == len(seeds)
        assert run.summary["review_count"] == 1
        assert session.scalar(sa.select(sa.func.count()).select_from(Company)) == len(seeds)
    assert calls[old] == 0
