from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from goulash.api.routers.session import DB, NO_STORE, require_buyer_csrf
from goulash.api.schemas.negotiations import ChangeContactStatus, ContactStatusResponse
from goulash.application.negotiations import SupplierProductNotFound, set_contact_status
from goulash.application.session import Buyer
from goulash.infrastructure.postgres.negotiations import PostgresNegotiationStore

router = APIRouter(tags=["selection"])


@router.put("/supplier-products/{id}/contact-status")
def put_contact_status(
    id: UUID, body: ChangeContactStatus, response: Response, db: DB,
    buyer: Annotated[Buyer, Depends(require_buyer_csrf)],
) -> ContactStatusResponse:
    try:
        status = set_contact_status(PostgresNegotiationStore(db), buyer.id, id, body.status)
    except SupplierProductNotFound:
        raise HTTPException(404, detail="supplier_product_not_found", headers=NO_STORE) from None
    response.headers.update(NO_STORE)
    return ContactStatusResponse(supplier_product_id=id, status=status)
