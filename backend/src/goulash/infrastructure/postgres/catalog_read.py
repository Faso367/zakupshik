"""Read the published catalog through the same PostgreSQL records as the importer."""

from collections import defaultdict
from collections.abc import Iterable, Set
from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from goulash.application import catalog
from goulash.domain.contact_status import ContactStatus
from goulash.domain.eligibility import Territory
from goulash.domain.offers import PriceKind, Quantity, Unit, kilograms
from goulash.domain.phone import phone_href
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_store import (
    CatalogStore, active_disputes, normalize_category_name, public_company_id,
)
from goulash.infrastructure.postgres.comments import comment_counts, public_comments
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs
from goulash.infrastructure.postgres.negotiations import contact_statuses
from goulash.infrastructure.postgres.session import buyers


# Search terms observed in the pilot. They resolve only to categories present in PostgreSQL.
PILOT_CATEGORY_SYNONYMS = {
    "мука пшеничная": "мука",
    "пшеничная мука": "мука",
    "картофель": "овощи",
    "пищевая упаковка": "упаковка",
    "вакуумные пакеты": "упаковка",
}


@dataclass(frozen=True)
class CompanySummary:
    supplier: catalog.Supplier
    contact: catalog.Contact | None
    comment_count: int
    authors_by_offer: dict[UUID, catalog.Author | None]


class PostgresCatalogReader:
    def __init__(self, session: Session):
        self.session = session
        self.store = CatalogStore(session)

    def statuses_for_products(self, buyer_id: UUID, product_ids: Set[UUID]) -> dict[UUID, ContactStatus]:
        return contact_statuses(self.session, buyer_id, product_ids)

    def _authors(self, ids: Iterable[UUID | None]) -> dict[UUID, catalog.Author]:
        ids = {author_id for author_id in ids if author_id is not None}
        if not ids:
            return {}
        rows = self.session.execute(
            select(buyers.c.id, buyers.c.display_name).where(buyers.c.id.in_(ids))
        )
        return {author_id: catalog.Author(author_id, name) for author_id, name in rows}

    def categories(self, query: str | None = None) -> tuple[catalog.Category, ...]:
        categories = self.store.list_categories()
        if query is not None:
            name = normalize_category_name(query)
            by_name = {category.normalized_name: category for category in categories}
            category = by_name.get(name)
            if category is None:
                category = by_name.get(PILOT_CATEGORY_SYNONYMS.get(name, ""))
            categories = [category] if category is not None else []
        authors = self._authors(category.author_id for category in categories)
        return tuple(
            catalog.Category(category.id, category.name, authors.get(category.author_id))
            for category in categories
        )

    def territories(self) -> tuple[catalog.TerritoryEntry, ...]:
        rows = self.store.list_territories()
        codes = {row.id: row.code for row in rows}
        return tuple(
            catalog.TerritoryEntry(row.code, row.name, row.kind, codes.get(row.parent_id))
            for row in rows
        )

    def _territories(self) -> dict[UUID, Territory]:
        territories = {item.id: item for item in self.store.list_territories()}
        result = {}
        for item in territories.values():
            ancestors = []
            seen = {item.id}
            parent = territories.get(item.parent_id)
            while parent is not None and parent.id not in seen:
                ancestors.append(parent.code)
                seen.add(parent.id)
                parent = territories.get(parent.parent_id)
            result[item.id] = Territory(item.code, tuple(ancestors))
        return result

    def territory(self, code: str) -> Territory | None:
        return next((area for area in self._territories().values() if area.code == code), None)

    def offers(
        self, *, category_id: UUID | None = None, offer_ids: Set[UUID] | None = None,
        filters: catalog.CatalogFilters | None = None, supplier_product_id: UUID | None = None,
    ) -> tuple[catalog.OfferRow, ...]:
        extra_conditions = []
        if supplier_product_id is not None:
            extra_conditions.append(db.Offer.supplier_product_id == supplier_product_id)
        if filters is not None and filters.has_comments is not None:
            has_comments = select(1).where(public_comments.c.supplier_id == db.Company.id).exists()
            extra_conditions.append(has_comments if filters.has_comments else ~has_comments)
        offers = self.store.list_offers(
            category_id, offer_ids=offer_ids, filters=filters, extra_conditions=extra_conditions,
        )
        if not offers:
            return ()
        companies = {offer.supplier_product.company_id: offer.supplier_product.company for offer in offers}
        summaries = self._companies(companies)
        territories = self._territories()
        disputes = active_disputes(self.session, _offer_disputes(offers))
        return tuple(
            _row(offer, summaries[offer.supplier_product.company_id], territories, disputes)
            for offer in offers
        )

    def search_offers(self, filters: catalog.CatalogFilters) -> tuple[catalog.OfferRow, ...]:
        return self.offers(category_id=filters.category_id, filters=filters)

    def supplier(self, supplier_id: UUID) -> catalog.SupplierCard | None:
        company = self.store.get_company(supplier_id)
        if company is None:
            return None
        summary = self._companies({company.id: company})[company.id]
        office = _facts(company.facts).get("office_address")
        territories = self._territories()
        offers = [offer for product in company.products for offer in product.offers]
        company_disputes = [fact for fact in company.facts if fact.status == "disputed"]
        disputes = active_disputes(self.session, [*company_disputes, *_offer_disputes(offers)])
        rows = tuple(_row(offer, summary, territories, disputes) for offer in offers)
        return catalog.SupplierCard(
            summary.supplier, summary.contact, summary.comment_count,
            catalog.Address(office.value, _evidence(office)) if office is not None else None,
            self._last_refresh(company.id), rows, tuple(disputes[fact.id] for fact in company_disputes),
        )

    def canonical_supplier_id(self, supplier_id: UUID) -> UUID | None:
        return public_company_id(self.session, supplier_id)

    def _last_refresh(self, supplier_id: UUID) -> catalog.RefreshSummary | None:
        job = PostgresRefreshJobs(self.session).latest(supplier_id)
        if job is None:
            return None
        return catalog.RefreshSummary(job.id, job.state.value, job.finished_at)

    def _companies(self, companies: dict[UUID, db.Company]) -> dict[UUID, CompanySummary]:
        bindings = defaultdict(list)
        refreshable = set()
        company_id = func.coalesce(db.SourceBinding.company_id, db.SupplierProduct.company_id)
        with_bindings = self.session.execute(
            select(company_id, db.SourceBinding, db.Source.crawl_mode)
            .join(db.Source, db.Source.id == db.SourceBinding.source_id)
            .outerjoin(db.Offer, db.Offer.id == db.SourceBinding.offer_id)
            .outerjoin(db.SupplierProduct, db.SupplierProduct.id == db.Offer.supplier_product_id)
            .where(or_(db.SourceBinding.company_id.in_(companies), db.SupplierProduct.company_id.in_(companies)))
        )
        for owner_id, binding, crawl_mode in with_bindings:
            bindings[owner_id].append(binding)
            if crawl_mode != "disabled":
                refreshable.add(owner_id)

        candidates = self.session.execute(
            select(db.SupplierProduct.company_id, db.ManualCandidate)
            .join(db.Offer, db.Offer.supplier_product_id == db.SupplierProduct.id)
            .join(db.ManualCandidate, db.ManualCandidate.offer_id == db.Offer.id)
            .where(db.SupplierProduct.company_id.in_(companies))
            .order_by(db.ManualCandidate.created_at, db.ManualCandidate.id)
        )
        candidates_by_company = defaultdict(list)
        for company_id, candidate in candidates:
            candidates_by_company[company_id].append(candidate)
        authors = self._authors(
            candidate.author_id for company_candidates in candidates_by_company.values() for candidate in company_candidates
        )
        counts = comment_counts(self.session, companies)
        return {
            company_id: _company_summary(
                company, bindings[company_id], candidates_by_company[company_id],
                authors, counts.get(company_id, 0), company_id in refreshable,
            )
            for company_id, company in companies.items()
        }


def _company_summary(
    company: db.Company,
    bindings: list[db.SourceBinding],
    candidates: list[db.ManualCandidate],
    authors: dict[UUID, catalog.Author],
    count: int,
    refresh_available: bool,
) -> CompanySummary:
    success = max(
        (binding for binding in bindings if binding.last_success_at is not None),
        key=lambda binding: (binding.last_success_at, binding.current_url),
        default=None,
    )
    primary = success or min(bindings, key=lambda binding: binding.current_url, default=None)
    candidate = next(iter(candidates), None)
    records = sorted(
        company.contacts,
        key=lambda rec: (rec.kind not in ("email", "phone", "form"), rec.kind, rec.value,
                         rec.source_url is None, rec.source_url or "", rec.id),
    )
    contacts = {}
    for record in records:
        if contact := catalog_contact(record):
            contacts.setdefault((contact.kind, contact.href or contact.value), contact)
    supplier = catalog.Supplier(
        company.id, company.name, company.verification_status,
        authors.get(candidate.author_id) if candidate is not None else None,
        primary.current_url if primary else candidate.submitted_url if candidate is not None else None,
        success.last_success_at if success else None,
        refresh_available, tuple(c for c in contacts.values() if c.kind in ("phone", "email")),
    )
    authors_by_offer = {}
    for entry in candidates:
        authors_by_offer.setdefault(entry.offer_id, authors.get(entry.author_id))
    return CompanySummary(supplier, next(iter(contacts.values()), None), count, authors_by_offer)


def catalog_contact(record: db.Contact) -> catalog.Contact | None:
    if record.kind == "text":
        href = None
    elif record.kind == "email":
        href = f"mailto:{record.value}"
    elif record.kind == "phone":
        href = phone_href(record.value)
    elif record.value.startswith(("https://", "http://")):
        href = record.value
    else:
        return None
    return catalog.Contact(record.kind, record.value, href, record.source_url)


def _facts(facts: Iterable[db.Fact]) -> dict[str, db.Fact]:
    current = sorted(
        (fact for fact in facts if fact.status == "current"),
        key=lambda fact: (fact.last_confirmed_at or fact.created_at, fact.id),
    )
    return {fact.kind: fact for fact in current}


def _offer_disputes(offers: Iterable[db.Offer]) -> list[db.Fact]:
    return [
        fact for offer in offers for facts in (offer.facts, *(rule.facts for rule in offer.delivery_rules))
        for fact in facts if fact.status == "disputed"
    ]


def _evidence(fact: db.Fact | None) -> catalog.Evidence | None:
    if fact is None or not fact.active_evidence:
        return None
    record = fact.active_evidence[0]
    return catalog.Evidence(record.url, record.excerpt, record.observed_at)


def _decimal(value: object | None) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


def _minimum(fact: db.Fact | None, kg_per_bag: Decimal | None) -> catalog.MinimumOrder | None:
    if fact is None:
        return None
    unit = fact.value["unit"].lower()
    return catalog.MinimumOrder(
        Decimal(fact.value["value"]), unit, _evidence(fact), kg_per_bag if unit == Unit.BAG else None,
    )


def _price(fact: db.Fact | None) -> catalog.OfferPrice:
    if fact is None:
        return catalog.OfferPrice(PriceKind.UNKNOWN)
    value = fact.value
    unit = value.get("unit")
    return catalog.OfferPrice(
        PriceKind(value.get("kind", "unknown")),
        _decimal(value.get("amount")), value.get("currency"),
        unit,
        _decimal(value.get("amount_to")), _evidence(fact),
    )


def _documents(fact: db.Fact | None) -> catalog.Documents:
    if fact is None:
        return catalog.Documents(catalog.DocumentKind.UNKNOWN)
    value = fact.value
    evidence = _evidence(fact)
    original_text = fact.original_text
    if fact.origin == "source" and fact.last_confirmed_at is not None:
        original_text = evidence.quote if evidence is not None else None
    return catalog.Documents(
        catalog.DocumentKind(value["kind"]), value.get("url"), evidence,
        value.get("text") or original_text,
    )


def _with_evidence(fact: db.Fact) -> dict:
    return {**fact.value, "evidence": _evidence(fact)}


def _delivery(
    rule: db.DeliveryRule, facts: dict[str, db.Fact], exclusions: tuple[Territory, ...],
    territories: dict[UUID, Territory], kg_per_bag: Decimal | None, author: catalog.Author | None,
) -> catalog.Delivery:
    territory = territories.get(rule.territory_id)
    coverage = facts.get("delivery_coverage")
    manual = coverage is not None and coverage.origin == "manual"
    tariff = facts.get("delivery_tariff")
    threshold = facts.get("free_delivery_threshold")
    lead_time = facts.get("delivery_lead_time")
    schedule = facts.get("delivery_schedule")
    pickup = facts.get("pickup_address")
    disputed_kinds = {fact.kind for fact in rule.facts if fact.status == "disputed"}
    minimum_kind = "minimum_order"
    if rule.method == "pickup" and ("pickup_minimum" in facts or "pickup_minimum" in disputed_kinds):
        minimum_kind = "pickup_minimum"
    minimum = _minimum(facts.get(minimum_kind), kg_per_bag)
    return catalog.Delivery(
        method="supplier" if rule.method == "supplier_delivery" else rule.method,
        territory=territory if _has_coverage(facts) else None,
        excluded=exclusions,
        evidence=catalog.ManualEvidence(author) if manual else _evidence(coverage),
        tariff=(
            catalog.Tariff(
                PriceKind(tariff.value["kind"]), _decimal(tariff.value.get("amount")),
                _decimal(tariff.value.get("amount_to")), tariff.value.get("currency"),
                tariff.value.get("unit"), _evidence(tariff), tariff.value.get("text"),
            ) if tariff is not None else None
        ),
        free_delivery_from=(
            catalog.FreeDelivery(
                Decimal(threshold.value["value"]),
                threshold.value.get("currency") or threshold.value["unit"],
                threshold.value.get("caveat"), _evidence(threshold),
            ) if threshold is not None else None
        ),
        lead_time=(
            {
                "min": lead_time.value.get("minimum"),
                "max": lead_time.value.get("maximum"),
                "unit": lead_time.value.get("unit"),
                "day_basis": lead_time.value.get("day_basis"),
                "start": lead_time.value.get("starts_at"),
                "end": lead_time.value.get("ends_at"),
                "text": lead_time.value.get("text"),
                "evidence": _evidence(lead_time),
            } if lead_time is not None else None
        ),
        schedule=_with_evidence(schedule) if schedule is not None else None,
        pickup=(
            {
                "address": pickup.value if pickup is not None else None,
                "minimum_order": minimum,
                "evidence": _evidence(pickup) or _evidence(coverage),
            } if rule.method == "pickup" else None
        ),
        address_exceptions=tuple(rule.address_exceptions),
        dispatch_location=rule.dispatch_location,
        origin=coverage.origin if coverage is not None else None,
        minimum_order=minimum,
        zone_excluded=rule.is_excluded,
        minimum_order_disputed=minimum_kind in disputed_kinds,
    )


def _has_coverage(facts: dict[str, db.Fact]) -> bool:
    coverage = facts.get("delivery_coverage")
    return (
        coverage is not None and coverage.value is True
        and (coverage.origin == "manual" or bool(coverage.active_evidence))
    )


def _row(
    offer: db.Offer, summary: CompanySummary, territories: dict[UUID, Territory],
    disputes: dict[UUID, catalog.DisputedFact],
) -> catalog.OfferRow:
    supplier = summary.supplier
    manual_entry = offer.id in summary.authors_by_offer
    author = summary.authors_by_offer.get(offer.id)
    if manual_entry:
        supplier = replace(supplier, author=author)
    product = catalog.Product(
        offer.supplier_product_id, supplier.id, offer.category_id, offer.supplier_product.name,
    )
    facts = _facts(fact for fact in offer.facts if fact.delivery_rule_id is None)
    package = facts.get("package_weight")
    kg_per_bag = (
        kilograms(Quantity(Decimal(package.value["value"]), package.value["unit"]))
        if package is not None else None
    )
    rules = [(rule, active) for rule in offer.delivery_rules if (active := _facts(rule.facts))]
    general_exclusions: dict[str, list[Territory]] = defaultdict(list)
    route_exclusions: dict[UUID, list[Territory]] = defaultdict(list)
    for rule, active in rules:
        if rule.is_excluded and rule.territory_id in territories and _has_coverage(active):
            territory = territories[rule.territory_id]
            if rule.parent_rule_id is None:
                general_exclusions[rule.method].append(territory)
            else:
                route_exclusions[rule.parent_rule_id].append(territory)

    includes = {
        rule.method for rule, active in rules if not rule.is_excluded and _has_coverage(active)
    }
    delivery = tuple(
        _delivery(
            rule, active, tuple(dict.fromkeys((*general_exclusions[rule.method], *route_exclusions[rule.id]))),
            territories, kg_per_bag, supplier.author,
        )
        for rule, active in rules
        if not rule.is_excluded or (
            rule.parent_rule_id is None and rule.method not in includes and _has_coverage(active)
        )
    )
    work_areas = tuple(dict.fromkeys(
        rule.territory for rule in delivery
        if rule.territory is not None and not rule.zone_excluded and rule.zone.source_confirmed
        and rule.method != "pickup"
    ))
    wholesale = facts.get("wholesale")
    listing = facts.get("product_listing")
    manual_candidate = manual_entry and _evidence(listing) is None
    pickup_fact = facts.get("pickup_available")
    pickup_available = pickup_fact.value if pickup_fact is not None and isinstance(pickup_fact.value, bool) else None
    if any(rule.method == "pickup" and not rule.zone_excluded for rule in delivery):
        pickup_available = True
    result = catalog.Offer(
        offer.id, offer.supplier_product_id, offer.warehouse,
        _minimum(facts.get("minimum_order"), kg_per_bag), _price(facts.get("price")),
        _documents(facts.get("documents")), delivery, kg_per_bag, work_areas,
        wholesale.value if wholesale is not None else None, manual_candidate, author=author,
        pickup_available=pickup_available,
        disputed=tuple(sorted(
            (disputes[fact.id] for fact in _offer_disputes((offer,))),
            key=lambda fact: (fact.kind, fact.scope_key, str(fact.delivery_rule_id)),
        )),
    )
    return catalog.OfferRow(supplier, product, result, summary.contact, summary.comment_count)
