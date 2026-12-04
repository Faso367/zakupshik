"""Adapters for the three flour suppliers verified in the pilot."""

from dataclasses import dataclass
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

from goulash.application.import_catalog import (
    Binding, DeliveryObservation, Observation, ObservedContact, Page, Snapshot,
    SourceError, SourceSpec, VerifiedIdentifier,
)


TORGMUKA = SourceSpec("torgmuka", "torgmuka", ("torgmuka.ru",))
ZERNOOPT = SourceSpec("zernoopt", "zernoopt", ("www.zernoopt.com",))
AZALIT = SourceSpec("opt_union", "opt_union", ("m.opt-union.ru",), kind="directory")
AZALIT_URL = "https://m.opt-union.ru/i_store/item_1003391919/muka-muka-pshenichnaya-melkim-i-krupnym-optom.html"
TORGMUKA_KEY = "flour-wholesale"
TORGMUKA_CARD_KEY = "flour-wholesale:card"
PILOT_BINDINGS = (
    (TORGMUKA, Binding(TORGMUKA.code, TORGMUKA_KEY, "https://torgmuka.ru/")),
    (TORGMUKA, Binding(TORGMUKA.code, TORGMUKA_CARD_KEY, "https://torgmuka.ru/vizitka/")),
    (ZERNOOPT, Binding(ZERNOOPT.code, "flour", "https://www.zernoopt.com/flour")),
    (AZALIT, Binding(AZALIT.code, "1003391919", AZALIT_URL)),
)


def compact(text: str) -> str:
    return " ".join(text.split())


class Markup(HTMLParser):
    def __init__(self, content: str):
        super().__init__()
        self.chunks: list[str] = []
        self.description: list[str] = []
        self.metadata: dict[str, str] = {}
        self.links: list[tuple[str, str, bool]] = []
        self._divs: list[bool] = []
        self._hidden = False
        self._href: str | None = None
        self._label: list[str] = []
        self.feed(content)
        self.close()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag in {"script", "style"}:
            self._hidden = True
        if tag == "div":
            inside = bool(self._divs and self._divs[-1])
            self._divs.append(inside or "description" in (attributes.get("class") or "").split())
        if tag == "meta" and (name := attributes.get("name")) and (content := attributes.get("content")):
            self.metadata.setdefault(name.lower(), compact(content))
        if tag == "a":
            self._href = attributes.get("href")
            self._label = []

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self._hidden = False
        if tag == "div" and self._divs:
            self._divs.pop()
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._label), bool(self._divs and self._divs[-1])))
            self._href = None

    def handle_data(self, data):
        data = compact(data)
        if data and not self._hidden:
            self.chunks.append(data)
            if self._divs and self._divs[-1]:
                self.description.append(data)
            if self._href is not None:
                self._label.append(data)


def find(chunks, pattern: str) -> str | None:
    return next((chunk for chunk in chunks if re.search(pattern, chunk, re.IGNORECASE)), None)


def required(value: str | None, what: str) -> str:
    if not value:
        raise SourceError("parse_error", f"Missing {what} on the expected supplier page", http_status=200)
    return value


def check_page(binding: Binding, page: Page, spec: SourceSpec, key: str, path: str) -> None:
    parts = urlsplit(page.url)
    if binding.source_code != spec.code or binding.external_key != key or parts.hostname not in spec.allowed_hosts:
        raise SourceError("identity_mismatch", "The page does not match the registered source")
    if re.fullmatch(path, parts.path) is None:
        raise SourceError("identity_mismatch", "The final URL does not match the registered supplier page")


def weight(facts, kind, excerpt, pattern):
    match = re.search(pattern, excerpt, re.IGNORECASE)
    if match:
        value = re.sub(r"\s", "", match[1]).replace(",", ".")
        facts.append(Observation(kind, {"value": value, "unit": "kg", "value_kg": value}, match[0]))


def documents(facts, markup: Markup, page: Page, claim: str | None, *, scoped=False):
    for href, label, inside in markup.links:
        url = urljoin(page.url, href)
        parts = urlsplit(url)
        if (
            (inside or not scoped) and re.search(r"сертификат|деклараци", label, re.IGNORECASE)
            and parts.scheme == "https" and parts.hostname == urlsplit(page.url).hostname
            and parts.path.lower().endswith(".pdf") and parts.username is None and parts.password is None
        ):
            facts.append(Observation("documents", {"kind": "linked", "url": url}, label))
            return
    if claim is not None:
        facts.append(Observation("documents", {"kind": "claimed"}, claim))


def contacts(markup: Markup):
    result = set()
    for href, label, _ in markup.links:
        if href.lower().startswith("tel:"):
            number = re.sub(r"[()\s-]", "", href[4:])
            if re.fullmatch(r"\+?7[0-9]{10}", number):
                result.add(ObservedContact("phone", "+" + number.lstrip("+")))
        elif href.lower().startswith("mailto:"):
            address = href[7:]
            if label.casefold() == address.casefold() and re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]+", address):
                result.add(ObservedContact("email", address))
    return tuple(sorted(result, key=lambda contact: (contact.kind, contact.value)))


@dataclass(frozen=True)
class TorgMukaAdapter:
    def parse(self, binding: Binding, page: Page) -> Snapshot:
        markup = Markup(page.text)
        if binding.external_key == TORGMUKA_CARD_KEY:
            return self._card(binding, page, markup)
        check_page(binding, page, TORGMUKA, TORGMUKA_KEY, "/")
        required(find(markup.chunks, r'©.*ООО\s*["«]ТоргМука'), "ТоргМука attribution")
        product = required(find(markup.chunks, r"пшеничная мука всех сортов"), "ТоргМука assortment")
        facts = [Observation("product_listing", "Мука пшеничная", product)]
        weight(facts, "minimum_order", markup.metadata.get("description", ""), r"от\s+(\d+(?:[.,]\d+)?)\s*кг")
        if quote := find(markup.chunks, r"рассчитаем стоимость под ваш объ[её]м"):
            facts.append(Observation("price", {"kind": "on_request"}, quote))
        documents(facts, markup, page, find(markup.chunks, r"продукция сертифицирована"))
        delivery = ()
        if coverage := find(markup.chunks, r"доставка в любую точку города и области"):
            city = required(find(markup.chunks, r"поставки муки.*Екатеринбурге и области"), "delivery territory identity")
            area_facts = [Observation("delivery_coverage", True, f"{city} {coverage}")]
            if schedule := find(markup.chunks, r"доставка\s+\d+\s+дней в неделю"):
                days = re.search(r"\d+", schedule)[0]
                area_facts.append(Observation("delivery_schedule", {"frequency": f"{days} дней в неделю"}, schedule))
            delivery = tuple(DeliveryObservation(code, tuple(area_facts)) for code in ("ekaterinburg", "sverdlovsk-oblast"))
        return Snapshot(
            binding, page.url, page.observed_at, "torgmuka/1", "ТоргМука", "Мука пшеничная", "Мука",
            facts=tuple(facts), delivery=delivery, contacts=contacts(markup),
        )

    def _card(self, binding: Binding, page: Page, markup: Markup) -> Snapshot:
        check_page(binding, page, TORGMUKA, TORGMUKA_CARD_KEY, "/vizitka/?")
        required(find(markup.chunks, r"мы\s*[—–-]\s*ТоргМука"), "ТоргМука attribution")
        product = required(find(markup.chunks, r"пшеничная мука для профессионалов"), "ТоргМука product")
        facts = [Observation("product_listing", "Мука пшеничная", product)]
        if quote := find(markup.chunks, r"от\s+\d+(?:[.,]\d+)?\s*кг"):
            weight(facts, "minimum_order", quote, r"от\s+(\d+(?:[.,]\d+)?)\s*кг")
        documents(facts, markup, page, find(markup.chunks, r"ГОСТ, сертификаты"))
        return Snapshot(
            binding, page.url, page.observed_at, "torgmuka/1", "ТоргМука", "Мука пшеничная", "Мука",
            facts=tuple(facts), contacts=contacts(markup), offer_binding_key=TORGMUKA_KEY,
        )


@dataclass(frozen=True)
class ZernooptAdapter:
    def parse(self, binding: Binding, page: Page) -> Snapshot:
        check_page(binding, page, ZERNOOPT, "flour", "/flour/?")
        markup = Markup(page.text)
        required(find(markup.chunks, r"ООО\s+Зерноопт"), "Зерноопт attribution")
        product = required(find(markup.chunks, r"мука пшеничная\s*[-–—]\s*высший сорт"), "Зерноопт assortment")
        facts = [Observation("product_listing", "Мука пшеничная", product)]
        if quote := find([markup.metadata.get("description", "")], r"Зерноопт, цена по запросу"):
            facts.append(Observation("price", {"kind": "on_request"}, quote))
        documents(facts, markup, page, None)
        office = find(markup.chunks, r"Екатеринбург.*\bофис\b")
        identifiers = []
        if credentials := find(markup.chunks, r"\bОГРН\s+[0-9]{13}.*\bИНН\s+[0-9]{10}"):
            for name in ("ИНН", "ОГРН"):
                kind = {"ИНН": "inn", "ОГРН": "ogrn"}[name]
                identifiers.append(VerifiedIdentifier(kind, re.search(fr"\b{name}\s+([0-9]+)", credentials)[1], credentials))
        return Snapshot(
            binding, page.url, page.observed_at, "zernoopt/1", "Зерноопт", "Мука пшеничная", "Мука",
            facts=tuple(facts), contacts=contacts(markup), legal_name="ООО Зерноопт",
            company_facts=(Observation("office_address", office, office),) if office else (),
            identifiers=tuple(identifiers),
        )


@dataclass(frozen=True)
class OptUnionAdapter:
    def parse(self, binding: Binding, page: Page) -> Snapshot:
        check_page(binding, page, AZALIT, "1003391919", r"/i_store/item_1003391919/[^/]+\.html")
        markup = Markup(page.text)
        required(find(markup.chunks, r"^Азалит, ООО$"), "Азалит attribution")
        description = required(find(markup.description, r"пшеничную муку"), "Азалит product description")
        facts = [Observation("product_listing", "Мука пшеничная", description)]
        weight(facts, "minimum_order", description, r"минимальный объ[её]м отгрузки\s+(\d[\d\s]*)\s*кг")
        weight(facts, "package_weight", description, r"упаковка\s+(\d[\d\s]*)\s*кг\s+мешок")
        claim = find([description], r"товар сертифицирован")
        documents(facts, markup, page, claim, scoped=True)
        if find([description], r"(?:^|[.!?]\s)доставка[.!?]"):
            area = DeliveryObservation(None, (Observation("delivery_coverage", True, "Доставка."),))
            delivery = (area,)
        else:
            delivery = ()
        phone = next((markup.chunks[i + 1] for i, label in enumerate(markup.chunks[:-1]) if label == "Телефон"), "")
        number = re.sub(r"[()\s-]", "", phone)
        published = (ObservedContact("phone", number),) if re.fullmatch(r"\+7[0-9]{10}", number) else ()
        office = find(markup.chunks, r"^Екатеринбург,\s+ул\.")
        return Snapshot(
            binding, page.url, page.observed_at, "opt_union/1", "Азалит", "Мука пшеничная", "Мука",
            facts=tuple(facts), contacts=published, delivery=delivery, legal_name="Азалит, ООО",
            company_facts=(Observation("office_address", office, office),) if office else (),
        )


PILOT_ADAPTERS = {
    TORGMUKA.adapter: TorgMukaAdapter(),
    ZERNOOPT.adapter: ZernooptAdapter(),
    AZALIT.adapter: OptUnionAdapter(),
}
