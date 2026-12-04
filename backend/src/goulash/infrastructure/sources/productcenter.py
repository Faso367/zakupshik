"""Discover and import a representative offer from each ProductCenter food producer."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from goulash.application.import_catalog import (
    Binding,
    Observation,
    ObservedContact,
    Page,
    PageClient,
    Snapshot,
    SourceError,
    SourceSpec,
    VerifiedIdentifier,
)
from goulash.domain.legal_identifiers import valid_identifier

HOST = "productcenter.ru"
SPEC = SourceSpec("productcenter", "productcenter", (HOST,), kind="directory", crawl_mode="discovery")
ADAPTER_VERSION = "productcenter/1"

_FOOD_SEGMENT = "catalog-produkty-pitaniia-45"
_LISTING = re.compile(
    rf"/producers/r-[a-z0-9-]+(?:/c-[a-z0-9-]+)?/{_FOOD_SEGMENT}(?:/page-[1-9][0-9]*)?"
)
_PRODUCER = re.compile(r"/producers/([1-9][0-9]*)/[a-z0-9-]+")
_PRODUCT = re.compile(r"/products/([1-9][0-9]*)/[a-z0-9-]+")
_PRODUCER_CATEGORY = re.compile(r"/producers/catalog-[a-z0-9-]+")
_EXTERNAL_KEY = re.compile(r"producer:([1-9][0-9]*):product:([1-9][0-9]*)")
_EMPTY_LIST_TEXT = "Нет результатов, удовлетворяющих условиям поиска. Попробуйте другую комбинацию."


@dataclass(frozen=True)
class _Product:
    id: str
    name: str
    url: str


@dataclass(frozen=True)
class _Profile:
    id: str
    url: str
    name: str
    categories: tuple[str, ...]
    products: tuple[_Product, ...]
    view: Tag


def _match_url(url: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        return None
    return pattern.fullmatch(parts.path)


def _link_url(page_url: str, link: Tag) -> str:
    try:
        return urljoin(page_url, str(link["href"]))
    except ValueError:
        return ""


def _text(node: Tag | None) -> str:
    return " ".join(node.get_text(" ", strip=True).split()) if node is not None else ""


def _error(code: str, message: str) -> SourceError:
    return SourceError(code, message, http_status=200)


def _card_links(
    block: Tag, card_selector: str, item_type: str, page_url: str, pattern: re.Pattern[str],
) -> Iterator[tuple[str, str, str]]:
    for card in block.select(card_selector):
        link = card.select_one(".ci_main > .text > a.link[href]")
        identity = card.select_one(f".ci_main > [data-item-type='{item_type}'][data-item-id]")
        if link is None or identity is None or not (name := _text(link)):
            continue
        url = _link_url(page_url, link)
        address = _match_url(url, pattern)
        if address is not None and address[1] == identity["data-item-id"]:
            yield address[1], url, name


def _profile(page: Page) -> _Profile:
    requested = _match_url(page.url, _PRODUCER)
    doc = BeautifulSoup(page.text, "html.parser")
    canonical = doc.select_one("head link[rel=canonical][href]")
    canonical_url = _link_url(page.url, canonical) if canonical is not None else ""
    canonical_match = _match_url(canonical_url, _PRODUCER)
    view = doc.select_one(".content > .space > .item_view.firm")
    if requested is None or canonical_match is None or requested[1] != canonical_match[1] or view is None:
        raise _error("parse_error", "ProductCenter producer profile identity could not be verified")

    profile_id = canonical_match[1]
    name = _text(view.select_one(".iv_head .iv_content > h1"))
    badge = view.select_one(".iv_head .iv_main_block > [data-item-type='1'][data-item-id]")
    if not name or len(name) > 160 or badge is None or badge["data-item-id"] != profile_id:
        raise _error("parse_error", "ProductCenter producer heading did not match its profile")

    categories = []
    for crumb in doc.select(".crumbs_list[itemscope] > li > div > a[itemprop=item][href]"):
        path = str(crumb["href"])
        if _PRODUCER_CATEGORY.fullmatch(path) and (label := _text(crumb)):
            categories.append((path, label))
    if not categories:
        raise _error("parse_error", "ProductCenter producer taxonomy could not be verified")
    if categories[0][0] != f"/producers/{_FOOD_SEGMENT}" or any(
        label.casefold() == "бад" for _, label in categories
    ):
        raise _error("out_of_scope", "ProductCenter profile is outside the food scope")

    products = view.select_one(".iv_bottom .iv_side > .iv_side_block > .firm_products")
    if products is None:
        raise _error("no_product", "ProductCenter profile has no producer-owned product block")
    cards = {
        key: _Product(key, title, url)
        for key, url, title in _card_links(products, ":scope > .card_item.product", "2", canonical_url, _PRODUCT)
    }
    if not cards:
        raise _error("parse_error", "ProductCenter producer-owned product cards could not be verified")
    return _Profile(profile_id, canonical_url, name, tuple(label for _, label in categories), tuple(cards.values()), view)


def _product_category(profile: _Profile, product: _Product) -> str:
    # The breadcrumb describes the company. Use a narrower category only when
    # its actual words also occur in the owned product's visible name.
    def words(value: str) -> list[str]:
        return re.findall(r"[^\W_]+", value.casefold().replace("ё", "е"))

    product_words = " " + " ".join(words(product.name)) + " "
    for label in reversed(profile.categories[1:]):
        if len(label) <= 80 and " " + " ".join(words(label)) + " " in product_words:
            return label
    return profile.categories[0]


def _legal_identity(view: Tag) -> tuple[str | None, tuple[VerifiedIdentifier, ...]]:
    fields: dict[str, set[str]] = {}
    for row in view.select(".tc_contacts .company_data tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) == 2:
            fields.setdefault(_text(cells[0]), set()).add(_text(cells[1]))
    identifiers = []
    for label, kind in (("ИНН", "inn"), ("ОГРН", "ogrn"), ("ОГРНИП", "ogrn")):
        values = {value for value in fields.get(label, ()) if len(set(value)) > 1 and valid_identifier(kind, value)}
        for value in sorted(values):
            identifiers.append(VerifiedIdentifier(kind, value, f"{label} {value}"))
    for kind in ("inn", "ogrn"):
        if len({item.value for item in identifiers if item.kind == kind}) > 1:
            raise _error("identity_mismatch", "ProductCenter profile reports conflicting legal identifiers")
    legal_names = fields.get("Наименование", set())
    return next(iter(legal_names), None) if len(legal_names) == 1 else None, tuple(dict.fromkeys(identifiers))


class ProductCenter:
    spec = SPEC

    def profile_urls(self, page: Page) -> Iterator[tuple[str, str]]:
        """Yield producer IDs and URLs from the main regional food listing."""
        if _match_url(page.url, _LISTING) is None:
            raise _error("unexpected_page", "Expected a regional ProductCenter food listing")
        doc = BeautifulSoup(page.text, "html.parser")
        main = doc.select_one("#center > .cards")
        if main is not None:
            found = False
            for key, url, _ in _card_links(main, ":scope > .card_item.firm", "1", page.url, _PRODUCER):
                found = True
                yield key, url
            if found:
                return
        # ProductCenter renders this marker in the main producer search area.
        # An empty cards container or an HTTP 404 alone does not prove zero results.
        has_card_markup = main is not None and (main.find(True) is not None or bool(_text(main)))
        if not has_card_markup and _text(doc.select_one("#center > .empty-list")) == _EMPTY_LIST_TEXT:
            return
        raise _error("parse_error", "ProductCenter listing has neither verified producer cards nor an empty state")

    def binding_for_profile(self, page: Page) -> Binding:
        profile = _profile(page)
        # Keep a single representative offer. Its native ID pins subsequent
        # refreshes to that same offer if card order or labels change.
        product = min(profile.products, key=lambda card: int(card.id))
        return Binding(SPEC.code, f"producer:{profile.id}:product:{product.id}", profile.url)

    def discover(
        self, client: PageClient, seeds: tuple[str, ...],
        *, on_error: Callable[[str, SourceError], None] | None = None,
    ) -> Iterator[Binding]:
        seen: set[str] = set()
        for seed in seeds:
            try:
                if _match_url(seed, _LISTING) is None:
                    raise SourceError("url_not_permitted", "Expected a regional ProductCenter food seed")
                profiles = tuple(self.profile_urls(client.fetch(seed)))
            except SourceError as exc:
                if on_error is None:
                    raise
                on_error(seed, exc)
                continue
            for key, url in profiles:
                if key in seen:
                    continue
                seen.add(key)
                try:
                    profile = client.fetch(url)
                    binding = self.binding_for_profile(profile)
                    if _EXTERNAL_KEY.fullmatch(binding.external_key)[1] != key:
                        raise _error("identity_mismatch", "ProductCenter producer differs from the listing card")
                except SourceError as exc:
                    if exc.code in {"out_of_scope", "no_product"}:
                        continue
                    if on_error is None:
                        raise
                    on_error(url, exc)
                    continue
                # The worker already has this exact HTTP response. The final
                # canonical evidence URL is emitted by parse().
                yield replace(binding, url=profile.url)

    def parse(self, binding: Binding, page: Page) -> Snapshot:
        key = _EXTERNAL_KEY.fullmatch(binding.external_key)
        if binding.source_code != SPEC.code or key is None:
            raise SourceError("identity_mismatch", "Invalid binding for ProductCenter")
        profile = _profile(page)
        registered = _match_url(binding.url, _PRODUCER)
        if registered is None or profile.id != key[1] or registered[1] != key[1]:
            raise _error("identity_mismatch", "ProductCenter page is for a different producer")
        product = next((card for card in profile.products if card.id == key[2]), None)
        if product is None:
            raise _error("product_not_present", "The registered product is missing from this producer profile")

        legal_name, identifiers = _legal_identity(profile.view)
        contact = profile.view.select_one(".tc_contacts .contact_information")
        contacts = []
        if profile.view.select_one(".iv_head .btn_ask") is not None:
            contacts.append(ObservedContact("form", profile.url))
        company_facts = [Observation("company_identity", profile.name, profile.name)]
        if contact is not None:
            for field, kind, pattern in (
                ("email", "email", r"[^\s@]+@[^\s@]+\.[^\s@]+"),
                ("telephone", "phone", r"\+?[0-9][0-9 ()-]{6,23}"),
            ):
                value = _text(contact.select_one(f"[itemprop='{field}']"))
                if re.fullmatch(pattern, value) and not value.lower().endswith("@" + HOST):
                    contacts.append(ObservedContact(kind, value))
            for field, kind in (
                ("address", "office_address"),
                ("addressRegion", "company_region"),
                ("addressLocality", "company_locality"),
            ):
                if value := _text(contact.select_one(f"[itemprop='{field}']")):
                    company_facts.append(Observation(kind, value, value))

        return Snapshot(
            binding=binding,
            page_url=profile.url,
            observed_at=page.observed_at,
            adapter_version=ADAPTER_VERSION,
            company_name=profile.name,
            product_name=product.name,
            category_name=_product_category(profile, product),
            facts=(Observation("product_identity", {"name": product.name, "url": product.url}, product.name),),
            contacts=tuple(contacts),
            company_facts=tuple(company_facts),
            legal_name=legal_name,
            identifiers=identifiers,
        )
