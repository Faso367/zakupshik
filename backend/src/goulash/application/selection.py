"""Operations on a selection resolved from the authenticated buyer."""

from typing import Protocol
from uuid import UUID

from goulash.application.catalog import Catalog, CatalogFilters, SelectionView


class OfferNotFound(Exception):
    pass


class SelectionStore(Protocol):
    def offer_ids(self, buyer_id: UUID) -> set[UUID]: ...

    def add_offer(self, buyer_id: UUID, offer_id: UUID) -> bool: ...

    def remove_offer(self, buyer_id: UUID, offer_id: UUID) -> None: ...


def read_selection(
    store: SelectionStore, catalog: Catalog, buyer_id: UUID, filters: CatalogFilters,
    *, compare: bool = False,
) -> SelectionView:
    view = catalog.selection(store.offer_ids(buyer_id), filters, buyer_id=buyer_id)
    if compare and not view.can_compare:
        return SelectionView((), view.total_companies, view.filtered_companies)
    return view


def select_offer(store: SelectionStore, buyer_id: UUID, offer_id: UUID) -> None:
    if not store.add_offer(buyer_id, offer_id):
        raise OfferNotFound


def unselect_offer(store: SelectionStore, buyer_id: UUID, offer_id: UUID) -> None:
    store.remove_offer(buyer_id, offer_id)
