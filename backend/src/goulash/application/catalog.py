"""Use the same offer facts for public search, cards, and private selections."""

from collections.abc import Iterable, Mapping, Set
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

from goulash.application.ports import CatalogContactStatuses, CatalogReader
from goulash.domain.contact_status import ContactStatus
from goulash.domain.eligibility import (
    Assessment,
    Condition,
    DeliveryZone,
    Eligibility,
    Territory,
    assess_minimum,
    assess_zone,
)
from goulash.domain.offers import Price, PriceKind, Quantity, Unit, at_most, price_at_most


@dataclass(frozen=True)
class Author:
    id: UUID
    display_name: str


@dataclass(frozen=True)
class Category:
    id: UUID
    name: str
    author: Author | None = None


@dataclass(frozen=True)
class TerritoryEntry:
    code: str
    name: str
    kind: str
    parent_code: str | None


@dataclass(frozen=True)
class Evidence:
    url: str
    quote: str
    observed_at: datetime


@dataclass(frozen=True)
class FactClaim:
    value: object
    evidence: Evidence


@dataclass(frozen=True)
class DisputedFact:
    kind: str
    scope_key: str
    delivery_rule_id: UUID | None
    claims: tuple[FactClaim, ...]


@dataclass(frozen=True)
class ManualEvidence:
    author: Author | None
    origin: str = "manual"


@dataclass(frozen=True)
class Address:
    text: str
    evidence: Evidence | None


@dataclass(frozen=True)
class Contact:
    kind: str
    value: str
    href: str | None
    source_url: str | None


@dataclass(frozen=True)
class Supplier:
    id: UUID
    name: str
    verification: str
    author: Author | None
    source_url: str | None
    updated_at: datetime | None
    refresh_available: bool
    direct_contacts: tuple[Contact, ...] = ()


@dataclass(frozen=True)
class Product:
    id: UUID
    supplier_id: UUID
    category_id: UUID
    name: str | None


@dataclass(frozen=True)
class MinimumOrder:
    value: Decimal
    unit: Unit | str
    evidence: Evidence | None
    kg_per_bag: Decimal | None = None

    @property
    def quantity(self) -> Quantity:
        return Quantity(self.value, self.unit)


@dataclass(frozen=True)
class OfferPrice(Price):
    evidence: Evidence | None = None


class DocumentKind(StrEnum):
    UNKNOWN = "unknown"
    CLAIMED = "claimed"
    LINKED = "linked"


@dataclass(frozen=True)
class Documents:
    kind: DocumentKind
    url: str | None = None
    evidence: Evidence | None = None
    text: str | None = None


@dataclass(frozen=True)
class Tariff:
    kind: PriceKind
    amount: Decimal | None
    amount_to: Decimal | None
    currency: str | None
    unit: str | None
    evidence: Evidence | None
    text: str | None = None


@dataclass(frozen=True)
class FreeDelivery:
    value: Decimal
    unit: str
    qualification: str | None
    evidence: Evidence | None

    def fits(self, ceiling: Quantity, kg_per_bag: Decimal | None) -> bool:
        try:
            unit = Unit(self.unit.lower())
        except ValueError:
            return False
        return at_most(Quantity(self.value, unit), ceiling, kg_per_bag) is True


@dataclass(frozen=True)
class Delivery:
    method: str
    territory: Territory | None
    excluded: tuple[Territory, ...]
    evidence: Evidence | ManualEvidence | None
    tariff: Tariff | None = None
    free_delivery_from: FreeDelivery | None = None
    lead_time: Mapping[str, object] | None = None
    schedule: Mapping[str, object] | None = None
    pickup: Mapping[str, object] | None = None
    address_exceptions: tuple[str, ...] = ()
    dispatch_location: str | None = None
    origin: str | None = None
    minimum_order: MinimumOrder | None = None
    zone_excluded: bool = False
    minimum_order_disputed: bool = False

    @property
    def territory_codes(self) -> tuple[str, ...]:
        return (self.territory.code,) if self.territory and not self.zone_excluded else ()

    @property
    def excluded_territory_codes(self) -> tuple[str, ...]:
        return tuple(territory.code for territory in self.excluded)

    @property
    def zone(self) -> DeliveryZone:
        return DeliveryZone(
            self.territory if not self.zone_excluded else None,
            self.excluded,
            bool(self.address_exceptions),
            isinstance(self.evidence, Evidence) and self.origin != "manual",
            self.origin == "manual",
        )


@dataclass(frozen=True)
class Offer:
    id: UUID
    supplier_product_id: UUID
    warehouse: str | None
    minimum_order: MinimumOrder | None
    price: OfferPrice
    documents: Documents
    delivery_rules: tuple[Delivery, ...] = ()
    kg_per_bag: Decimal | None = None
    work_areas: tuple[Territory, ...] = ()
    wholesale: bool | None = None
    manual_candidate: bool = False
    author: Author | None = None
    disputed: tuple[DisputedFact, ...] = ()
    pickup_available: bool | None = None


@dataclass(frozen=True)
class OfferRow:
    supplier: Supplier
    product: Product
    offer: Offer
    contact: Contact | None
    comment_count: int


@dataclass(frozen=True)
class RefreshSummary:
    id: UUID
    status: str
    finished_at: datetime | None


@dataclass(frozen=True)
class SupplierCard:
    supplier: Supplier
    contact: Contact | None
    comment_count: int
    office_address: Address | None
    last_refresh: RefreshSummary | None
    rows: tuple[OfferRow, ...]
    disputed: tuple[DisputedFact, ...] = ()


class DeliveryFilter(StrEnum):
    CONFIRMED = "confirmed"
    UNKNOWN = "unknown"
    PICKUP = "pickup"
    FREE_THRESHOLD = "free_threshold"


class DocumentsFilter(StrEnum):
    KNOWN = "known"
    LINKED = "linked"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class CatalogFilters:
    category_id: UUID | None = None
    territory: Territory | None = None
    order: Quantity | None = None
    max_minimum: Quantity | None = None
    max_price: Price | None = None
    price_known: bool | None = None
    price_kind: PriceKind | None = None
    documents: DocumentsFilter | None = None
    delivery: DeliveryFilter | None = None
    max_free_delivery: Quantity | None = None
    work_area: Territory | None = None
    work_area_known: bool | None = None
    has_comments: bool | None = None
    contact_status: ContactStatus | None = None
    wholesale: bool | None = None


@runtime_checkable
class CatalogSearchReader(Protocol):
    def search_offers(self, filters: CatalogFilters) -> tuple[OfferRow, ...]: ...


@dataclass(frozen=True)
class EvaluatedOffer:
    row: OfferRow
    assessment: Assessment
    delivery: Delivery | None
    minimum_order: MinimumOrder | None
    contact_status: ContactStatus | None
    selected: bool | None


@dataclass(frozen=True)
class SelectionView:
    items: tuple[EvaluatedOffer, ...]
    total_companies: int
    filtered_companies: int

    @property
    def can_compare(self) -> bool:
        return self.filtered_companies >= 2


@dataclass(frozen=True)
class EvaluatedCard:
    card: SupplierCard
    items: tuple[EvaluatedOffer, ...]


class SupplierNotFound(Exception):
    pass


class UnknownTerritory(Exception):
    def __init__(self, code: str, field: str = "territory_code"):
        super().__init__(code)
        self.field = field


def _evaluate_routes(
    row: OfferRow,
    filters: CatalogFilters,
    contact_status: ContactStatus | None,
    selected: bool | None,
) -> tuple[EvaluatedOffer, ...]:
    offer = row.offer
    target = filters.territory
    pickup_only = filters.delivery == DeliveryFilter.PICKUP
    routes = () if pickup_only else tuple(rule for rule in offer.delivery_rules if rule.method != "pickup")
    if not routes:
        routes = tuple(rule for rule in offer.delivery_rules if rule.method == "pickup" and not rule.zone_excluded)
    candidates = []
    for rule in routes or (None,):
        zone = rule.zone if rule is not None and (pickup_only or rule.method != "pickup") else DeliveryZone(None)
        location = assess_zone(zone, target) if target is not None else None
        if rule is not None and rule.minimum_order_disputed:
            minimum = None
        else:
            minimum = (rule.minimum_order if rule is not None else None) or offer.minimum_order
        assessment = Assessment(
            location,
            assess_minimum(minimum.quantity if minimum else None, filters.order, offer.kg_per_bag),
        )
        candidates.append(EvaluatedOffer(row, assessment, rule, minimum, contact_status, selected))
    return tuple(sorted(candidates, key=_route_ordering))


def _route_ordering(item: EvaluatedOffer) -> tuple[int, int, int, bool]:
    status_order = {Eligibility.MATCH: 0, Eligibility.CLARIFY: 1, Eligibility.EXCLUDED: 2}
    delivery = item.delivery
    territory = delivery.territory if delivery else None
    specificity = len(territory.ancestors) if territory else -1
    return (
        status_order[item.assessment.status],
        -item.assessment.confirmed_conditions,
        -specificity,
        delivery is None or delivery.evidence is None,
    )


def evaluate_offer(
    row: OfferRow,
    filters: CatalogFilters,
    contact_status: ContactStatus | None = None,
    selected: bool | None = None,
) -> EvaluatedOffer:
    candidates = _evaluate_routes(row, filters, contact_status, selected)
    for candidate in candidates:
        if _matches_route(candidate, filters):
            return candidate
    # A full card also shows products outside the search, with their ordinary route.
    if filters.delivery == DeliveryFilter.PICKUP:
        return _evaluate_routes(row, replace(filters, delivery=None), contact_status, selected)[0]
    return candidates[0]


def _filtered_offer(
    row: OfferRow,
    filters: CatalogFilters,
    contact_status: ContactStatus | None,
    selected: bool | None,
) -> EvaluatedOffer | None:
    offer = row.offer
    if filters.category_id is not None and filters.category_id != row.product.category_id:
        return None
    if (
        filters.territory is not None
        and offer.manual_candidate
        and not offer.work_areas
        and not any(
            (rule.method != "pickup" or filters.delivery == DeliveryFilter.PICKUP)
            and rule.territory is not None and not rule.zone_excluded
            for rule in offer.delivery_rules
        )
    ):
        return None
    if filters.contact_status is not None and filters.contact_status != contact_status:
        return None
    if filters.has_comments is not None and filters.has_comments != bool(row.comment_count):
        return None
    if filters.wholesale is not None and offer.wholesale != filters.wholesale:
        return None
    if filters.max_price is not None and not price_at_most(offer.price, filters.max_price, offer.kg_per_bag):
        return None
    if filters.price_kind is not None and filters.price_kind != offer.price.kind:
        return None
    if filters.price_known is not None and filters.price_known != (offer.price.amount is not None):
        return None
    if filters.documents == DocumentsFilter.KNOWN and offer.documents.kind == DocumentKind.UNKNOWN:
        return None
    if filters.documents == DocumentsFilter.LINKED and offer.documents.kind != DocumentKind.LINKED:
        return None
    if filters.documents == DocumentsFilter.UNKNOWN and offer.documents.kind != DocumentKind.UNKNOWN:
        return None
    if filters.work_area_known is not None and filters.work_area_known != bool(offer.work_areas):
        return None
    if filters.work_area is not None and not any(
        _confirmed_delivery(rule, filters.work_area) for rule in offer.delivery_rules
    ):
        return None
    candidates = _evaluate_routes(row, filters, contact_status, selected)
    if filters.delivery == DeliveryFilter.UNKNOWN and any(
        _confirmed_delivery(candidate.delivery, filters.territory) for candidate in candidates
    ):
        return None
    return next(
        (candidate for candidate in candidates if _matches_route(candidate, filters)),
        None,
    )


def _confirmed_delivery(delivery: Delivery | None, target: Territory | None) -> bool:
    return (
        delivery is not None
        and delivery.method != "pickup"
        and not delivery.zone_excluded
        and assess_zone(delivery.zone, target) == Condition(Eligibility.MATCH)
    )


def _matches_route(item: EvaluatedOffer, filters: CatalogFilters) -> bool:
    if item.assessment.status == Eligibility.EXCLUDED:
        return False
    delivery = item.delivery
    if filters.delivery == DeliveryFilter.PICKUP and delivery is None:
        return False
    minimum = item.minimum_order
    kg_per_bag = item.row.offer.kg_per_bag
    if filters.max_minimum is not None and (
        minimum is None or at_most(minimum.quantity, filters.max_minimum, kg_per_bag) is not True
    ):
        return False
    if filters.delivery == DeliveryFilter.CONFIRMED and not _confirmed_delivery(delivery, filters.territory):
        return False
    if filters.delivery == DeliveryFilter.FREE_THRESHOLD or filters.max_free_delivery is not None:
        if delivery is None or delivery.zone_excluded or delivery.method == "pickup":
            return False
        if filters.territory is not None and delivery.territory is None:
            return False
        threshold = delivery.free_delivery_from
        return threshold is not None and (
            filters.max_free_delivery is None or threshold.fits(filters.max_free_delivery, kg_per_bag)
        )
    return True


def filter_offers(
    rows: Iterable[OfferRow],
    filters: CatalogFilters,
    *,
    statuses: Mapping[UUID, ContactStatus] | None = None,
    selected_ids: Set[UUID] | None = None,
) -> tuple[EvaluatedOffer, ...]:
    """Filter individual offers. A status mapping exists only for an authenticated buyer."""
    matches = (
        _filtered_offer(
            row,
            filters,
            statuses.get(row.product.id, ContactStatus.NOT_CONTACTED) if statuses is not None else None,
            row.offer.id in selected_ids if selected_ids is not None else None,
        )
        for row in rows
    )
    return tuple(sorted((match for match in matches if match is not None), key=_ordering))


def _ordering(item: EvaluatedOffer) -> tuple[bool, int, str, UUID, UUID]:
    return (
        item.assessment.status != Eligibility.MATCH,
        -item.assessment.confirmed_conditions,
        item.row.supplier.name.casefold(),
        item.row.supplier.id,
        item.row.offer.id,
    )


class Catalog:
    def __init__(
        self, reader: CatalogReader, contact_statuses: CatalogContactStatuses | None = None,
    ):
        self.reader = reader
        self.contact_statuses = contact_statuses

    def resolve_territory(self, code: str | None) -> Territory | None:
        if code is None or code == "any":
            return None
        territory = self.reader.territory(code)
        if territory is None:
            raise UnknownTerritory(code)
        return territory

    def categories(self, query: str | None = None) -> tuple[Category, ...]:
        return self.reader.categories(query)

    def territories(self) -> tuple[TerritoryEntry, ...]:
        return self.reader.territories()

    def _statuses(
        self, rows: Iterable[OfferRow], buyer_id: UUID | None,
    ) -> Mapping[UUID, ContactStatus] | None:
        if buyer_id is None or self.contact_statuses is None:
            return None
        return self.contact_statuses.statuses_for_products(buyer_id, {row.product.id for row in rows})

    def search(
        self, filters: CatalogFilters, *, buyer_id: UUID | None = None,
        selected_ids: Set[UUID] | None = None,
    ) -> tuple[EvaluatedOffer, ...]:
        if isinstance(self.reader, CatalogSearchReader):
            rows = self.reader.search_offers(filters)
        else:
            rows = self.reader.offers(category_id=filters.category_id)
        visible = filter_offers(rows, filters, statuses=self._statuses(rows, buyer_id), selected_ids=selected_ids)
        best: dict[UUID, EvaluatedOffer] = {}
        for match in visible:
            best.setdefault(match.row.supplier.id, match)
        return tuple(best.values())

    def selection(
        self, offer_ids: Set[UUID], filters: CatalogFilters, *, buyer_id: UUID,
    ) -> SelectionView:
        """Read only offer IDs already checked against the buyer's selection."""
        rows = self.reader.offers(offer_ids=offer_ids)
        items = filter_offers(rows, filters, statuses=self._statuses(rows, buyer_id), selected_ids=offer_ids)
        return SelectionView(
            items,
            len({row.supplier.id for row in rows}),
            len({item.row.supplier.id for item in items}),
        )

    def supplier(
        self, supplier_id: UUID, filters: CatalogFilters, *, buyer_id: UUID | None = None,
        selected_ids: Set[UUID] | None = None,
    ) -> EvaluatedCard:
        card = self.reader.supplier(supplier_id)
        if card is None:
            canonical_id = self.reader.canonical_supplier_id(supplier_id)
            if canonical_id is not None and canonical_id != supplier_id:
                card = self.reader.supplier(canonical_id)
        if card is None:
            raise SupplierNotFound(supplier_id)
        statuses = self._statuses(card.rows, buyer_id)
        items = tuple(
            evaluate_offer(
                row, filters,
                statuses.get(row.product.id, ContactStatus.NOT_CONTACTED) if statuses is not None else None,
                row.offer.id in selected_ids if selected_ids is not None else None,
            )
            for row in card.rows
        )
        return EvaluatedCard(card, items)
