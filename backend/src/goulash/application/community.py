"""Creation of public categories and candidates by authenticated buyers."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from goulash.application.catalog import (
    CatalogFilters,
    Category,
    EvaluatedOffer,
    OfferRow,
    SupplierNotFound,
    evaluate_offer,
)
from goulash.application.session import Buyer


@dataclass(frozen=True)
class ManualContact:
    kind: str
    value: str


@dataclass(frozen=True)
class ManualLeadTime:
    min: int | None
    max: int | None
    unit: str | None
    start: str | None
    end: str | None
    text: str | None


@dataclass(frozen=True)
class ManualThreshold:
    value: Decimal
    unit: str
    qualification: str | None


@dataclass(frozen=True)
class ManualDelivery:
    territory_codes: tuple[str, ...]
    method: str | None
    dispatch_location: str | None
    tariff_text: str | None
    lead_time: ManualLeadTime | None
    schedule: str | None
    free_delivery_from: ManualThreshold | None
    pickup_available: bool | None
    pickup_info: str | None


@dataclass(frozen=True)
class CandidateDraft:
    name: str
    category_id: UUID
    source_url: str | None
    contact: ManualContact | None
    delivery: ManualDelivery | None


@dataclass(frozen=True)
class CandidateResult:
    supplier_id: UUID
    offer_id: UUID
    created: bool


class CategoryExists(Exception):
    pass


class CategoryNotFound(Exception):
    pass


class DeliveryTerritoryNotFound(Exception):
    pass


class CandidateKeyConflict(Exception):
    pass


class CommunityStore(Protocol):
    def save_category(self, name: str, buyer: Buyer) -> Category: ...

    def save_candidate(
        self, draft: CandidateDraft, buyer_id: UUID, key: str, request_digest: str
    ) -> CandidateResult: ...

    def candidate_offer(self, offer_id: UUID) -> OfferRow | None: ...


def create_category(store: CommunityStore, name: str, buyer: Buyer) -> Category:
    return store.save_category(name, buyer)


def create_candidate(
    store: CommunityStore, draft: CandidateDraft, buyer_id: UUID, key: str, request_digest: str
) -> CandidateResult:
    return store.save_candidate(draft, buyer_id, key, request_digest)


def read_candidate_offer(store: CommunityStore, candidate: CandidateResult, *, selected: bool) -> EvaluatedOffer:
    row = store.candidate_offer(candidate.offer_id)
    if row is None:
        raise SupplierNotFound(candidate.supplier_id)
    return evaluate_offer(row, CatalogFilters(), selected=selected)
