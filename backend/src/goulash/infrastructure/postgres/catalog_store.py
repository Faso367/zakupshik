"""Catalog reads and identity writes on a caller-owned synchronous Session."""

from collections.abc import Iterable, Set
from unicodedata import normalize
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload
from sqlalchemy.sql import ColumnElement

from goulash.application.catalog import (
    CatalogFilters, DeliveryFilter, DisputedFact, DocumentsFilter, Evidence, FactClaim,
)
from goulash.domain.eligibility import Territory as RequestedTerritory
from goulash.domain.offers import PriceKind
from goulash.infrastructure.postgres.catalog_models import (
    Category,
    Company,
    CompanyIdentifier,
    DeliveryRule,
    Fact,
    FactEvidence,
    Offer,
    SourceBinding,
    SourceBindingKey,
    SupplierProduct,
    Territory,
)


def normalize_category_name(name: str) -> str:
    folded = normalize("NFKC", name).casefold()
    return " ".join(normalize("NFKC", folded).split())


def public_company_id(session: Session, company_id: UUID, *, lock: bool = False) -> UUID | None:
    """Resolve a public identity and optionally synchronize a dependent write with merge."""
    seen = set()
    while company_id not in seen:
        row = session.execute(
            select(Company.publication_status, Company.merged_into_id).where(Company.id == company_id),
        ).one_or_none()
        if row is None:
            return None
        if row.merged_into_id is not None:
            seen.add(company_id)
            company_id = row.merged_into_id
            continue
        if row.publication_status != "published":
            return None
        if not lock:
            return company_id
        locked = session.scalar(
            select(Company.id).where(Company.id == company_id, Company.publication_status == "published")
            .with_for_update(read=True, key_share=True),
        )
        if locked is not None:
            return locked
        # A merge may have finished while PostgreSQL was acquiring the row lock.
    return None


_VISIBLE_FACTS = Fact.status.in_(("current", "disputed"))
_COMPANY_DETAILS = (
    selectinload(Company.contacts),
    selectinload(Company.facts.and_(_VISIBLE_FACTS)).selectinload(Fact.active_evidence),
)
_OFFER_DETAILS = (
    selectinload(Offer.facts.and_(_VISIBLE_FACTS, Fact.delivery_rule_id.is_(None))).selectinload(Fact.active_evidence),
    selectinload(Offer.delivery_rules)
    .selectinload(DeliveryRule.facts.and_(_VISIBLE_FACTS))
    .selectinload(Fact.active_evidence),
)


def active_disputes(session: Session, facts: list[Fact]) -> dict[UUID, DisputedFact]:
    if not facts:
        return {}
    peer = aliased(Fact)
    rows = session.execute(
        select(Fact.id, peer.value, FactEvidence)
        .join_from(Fact, peer, and_(
            or_(Fact.offer_id == peer.offer_id, Fact.company_id == peer.company_id),
            Fact.delivery_rule_id.is_not_distinct_from(peer.delivery_rule_id),
            Fact.kind == peer.kind, Fact.scope_key == peer.scope_key,
        ))
        .join(FactEvidence, FactEvidence.fact_id == peer.id)
        .join(SourceBinding, SourceBinding.id == FactEvidence.source_binding_id)
        .where(
            Fact.id.in_([fact.id for fact in facts]),
            FactEvidence.observed_at == SourceBinding.last_success_at,
        )
        .distinct(Fact.id, FactEvidence.source_binding_id)
        .order_by(Fact.id, FactEvidence.source_binding_id, FactEvidence.observed_at.desc(), FactEvidence.id),
    )
    claims_by_fact = {fact.id: [] for fact in facts}
    for fact_id, value, witness in rows:
        claims_by_fact[fact_id].append(FactClaim(value, Evidence(witness.url, witness.excerpt, witness.observed_at)))
    return {
        fact.id: DisputedFact(fact.kind, fact.scope_key, fact.delivery_rule_id, tuple(sorted(
            claims_by_fact[fact.id], key=lambda claim: (
                claim.evidence.url, claim.evidence.observed_at, claim.evidence.quote,
            ),
        )))
        for fact in facts
    }


def _offer_fact(kind: str):
    # Match the reader's selection when more than one current scope supplies this kind.
    return (
        select(Fact.value)
        .where(
            Fact.offer_id == Offer.id, Fact.delivery_rule_id.is_(None),
            Fact.kind == kind, Fact.status == "current",
        )
        .order_by(func.coalesce(Fact.last_confirmed_at, Fact.created_at).desc(), Fact.id.desc())
        .limit(1)
        .correlate(Offer)
        .scalar_subquery()
    )


def _confirmed_coverage(target: RequestedTerritory | None):
    query = (
        select(1)
        .select_from(DeliveryRule)
        .join(Territory, Territory.id == DeliveryRule.territory_id)
        .join(Fact, (
            (Fact.delivery_rule_id == DeliveryRule.id)
            & (Fact.kind == "delivery_coverage")
            & (Fact.status == "current")
            & (Fact.origin == "source")
            & (Fact.value == func.to_jsonb(True))
        ))
        .where(
            DeliveryRule.offer_id == Offer.id, DeliveryRule.method != "pickup",
            DeliveryRule.is_excluded.is_(False), Fact.active_evidence.any(),
        )
        .correlate(Offer)
    )
    if target is not None:
        query = query.where(
            Territory.code.in_((target.code, *target.ancestors)), DeliveryRule.address_exceptions == [],
        )
    return query.exists()


def _search_conditions(filters: CatalogFilters):
    if filters.delivery == DeliveryFilter.CONFIRMED:
        yield _confirmed_coverage(filters.territory)
    if filters.delivery == DeliveryFilter.PICKUP:
        yield Offer.delivery_rules.any(and_(DeliveryRule.method == "pickup", DeliveryRule.is_excluded.is_(False)))
    if filters.work_area is not None:
        yield _confirmed_coverage(filters.work_area)
    if filters.work_area_known is True:
        yield _confirmed_coverage(None)
    if filters.wholesale is not None:
        yield _offer_fact("wholesale") == func.to_jsonb(filters.wholesale)
    if filters.documents is not None:
        kind = func.coalesce(_offer_fact("documents")["kind"].as_string(), "unknown")
        if filters.documents == DocumentsFilter.KNOWN:
            yield kind != "unknown"
        else:
            yield kind == filters.documents.value
    if filters.price_kind is not None or filters.price_known is not None or filters.max_price is not None:
        price = _offer_fact("price")
        kind = func.coalesce(price["kind"].as_string(), PriceKind.UNKNOWN.value)
        if filters.price_kind is not None:
            yield kind == filters.price_kind.value
        if filters.price_known is not None:
            amount = price["amount"].as_string()
            yield amount.is_not(None) if filters.price_known else amount.is_(None)
        if filters.max_price is not None:
            yield kind.in_((PriceKind.FIXED.value, PriceKind.ESTIMATE.value, PriceKind.RANGE.value))
            yield price["currency"].as_string() == filters.max_price.currency
    if filters.max_minimum is not None:
        # A pickup route can supply the minimum even when the offer has no other route.
        yield Offer.facts.any(and_(
            Fact.kind.in_(("minimum_order", "pickup_minimum")), Fact.status == "current",
        ))
    if filters.delivery == DeliveryFilter.FREE_THRESHOLD or filters.max_free_delivery is not None:
        yield Offer.delivery_rules.any(and_(
            DeliveryRule.method != "pickup", DeliveryRule.is_excluded.is_(False),
            DeliveryRule.facts.any(and_(Fact.kind == "free_delivery_threshold", Fact.status == "current")),
        ))


class CatalogStore:
    def __init__(self, session: Session):
        self.session = session

    def list_categories(self) -> list[Category]:
        return list(self.session.scalars(select(Category).order_by(Category.normalized_name, Category.id)))

    def list_territories(self) -> list[Territory]:
        return list(self.session.scalars(select(Territory).order_by(Territory.code)))

    def get_territory(self, code: str) -> Territory | None:
        return self.session.scalar(select(Territory).where(Territory.code == code))

    def get_company(self, company_id: UUID) -> Company | None:
        """Read a published card with its products, offers, and visible conditions."""
        statement = (
            select(Company)
            .where(Company.id == company_id, Company.publication_status == "published")
            .options(
                *_COMPANY_DETAILS,
                selectinload(Company.products).selectinload(SupplierProduct.offers).options(*_OFFER_DETAILS),
            )
        )
        return self.session.scalar(statement)

    def list_offers(
        self, category_id: UUID | None = None, *, offer_ids: Set[UUID] | None = None,
        filters: CatalogFilters | None = None, extra_conditions: Iterable[ColumnElement[bool]] = (),
    ) -> list[Offer]:
        """Apply SQL predicates before hydrating the offers and their public conditions."""
        if offer_ids is not None and not offer_ids:
            return []
        statement = (
            select(Offer)
            .join(Offer.supplier_product)
            .join(SupplierProduct.company)
            .where(Company.publication_status == "published")
            .options(
                *_OFFER_DETAILS,
                selectinload(Offer.supplier_product)
                .selectinload(SupplierProduct.company)
                .selectinload(Company.contacts),
            )
            .order_by(Company.name, Company.id, Offer.id)
        )
        if category_id is not None:
            statement = statement.where(Offer.category_id == category_id)
        if offer_ids is not None:
            statement = statement.where(Offer.id.in_(offer_ids)).order_by(None).order_by(Offer.id)
        if filters is not None:
            statement = statement.where(*_search_conditions(filters))
        statement = statement.where(*extra_conditions)
        return list(self.session.scalars(statement))

    def add(self, *rows: object) -> None:
        """Stage writes and allocate IDs. The caller owns commit and rollback."""
        self.session.add_all(rows)
        self.session.flush()

    def get_binding(
        self, source_id: UUID, external_key: str, *, for_update: bool = False,
    ) -> SourceBinding | None:
        statement = (
            select(SourceBinding)
            .join(SourceBinding.keys)
            .where(SourceBindingKey.source_id == source_id, SourceBindingKey.external_key == external_key)
        )
        if for_update:
            statement = statement.with_for_update(of=SourceBinding).execution_options(populate_existing=True)
        return self.session.scalar(statement)

    def add_binding_key(self, binding: SourceBinding, external_key: str) -> None:
        # The unique key is authoritative for writes from every adapter.
        self.add(SourceBindingKey(source_id=binding.source_id, binding_id=binding.id, external_key=external_key))

    def create_binding(self, binding: SourceBinding, external_key: str) -> SourceBinding:
        self.add(binding)
        self.add_binding_key(binding, external_key)
        return binding

    def record_verified_url(
        self, binding_id: UUID, url: str, *, external_key: str | None = None,
    ) -> SourceBinding:
        """Record a verified move. A conflicting alias surfaces as an integrity error."""
        binding = self.session.execute(
            select(SourceBinding).where(SourceBinding.id == binding_id)
            .with_for_update().execution_options(populate_existing=True)
        ).scalar_one()
        if external_key is not None:
            existing = self.get_binding(binding.source_id, external_key)
            if existing is None or existing.id != binding.id:
                self.add_binding_key(binding, external_key)
        if binding.current_url != url:
            binding.previous_urls = list(dict.fromkeys([*binding.previous_urls, binding.current_url]))
            binding.current_url = url
            self.session.flush()
        return binding

    def get_company_identifier(self, kind: str, value: str) -> CompanyIdentifier | None:
        return self.session.get(CompanyIdentifier, (kind, value))
