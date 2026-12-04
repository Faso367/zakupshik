"""Read-side dependencies of the catalog."""

from collections.abc import Mapping, Set
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from goulash.domain.contact_status import ContactStatus
from goulash.domain.eligibility import Territory

if TYPE_CHECKING:
    from goulash.application.catalog import Category, OfferRow, SupplierCard, TerritoryEntry


class CatalogReader(Protocol):
    def categories(self, query: str | None = None) -> tuple["Category", ...]: ...

    def territories(self) -> tuple["TerritoryEntry", ...]: ...

    def territory(self, code: str) -> Territory | None: ...

    def offers(
        self, *, category_id: UUID | None = None, offer_ids: Set[UUID] | None = None
    ) -> tuple["OfferRow", ...]: ...

    def supplier(self, supplier_id: UUID) -> "SupplierCard | None": ...

    def canonical_supplier_id(self, supplier_id: UUID) -> UUID | None: ...


class CatalogContactStatuses(Protocol):
    def statuses_for_products(
        self, buyer_id: UUID, product_ids: Set[UUID]
    ) -> Mapping[UUID, ContactStatus]: ...
