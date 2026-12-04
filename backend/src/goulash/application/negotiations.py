"""Personal communication status for a specific supplier product."""

from typing import Protocol
from uuid import UUID


from goulash.domain.contact_status import ContactStatus


class SupplierProductNotFound(Exception):
    pass


class NegotiationStore(Protocol):
    def save_contact_status(self, buyer_id: UUID, product_id: UUID, status: ContactStatus) -> bool: ...


def set_contact_status(
    store: NegotiationStore, buyer_id: UUID, product_id: UUID, status: ContactStatus
) -> ContactStatus:
    if not store.save_contact_status(buyer_id, product_id, status):
        raise SupplierProductNotFound
    return status
