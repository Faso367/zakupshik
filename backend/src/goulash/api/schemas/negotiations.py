from uuid import UUID

from pydantic import BaseModel, ConfigDict

from goulash.domain.contact_status import ContactStatus


class ChangeContactStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ContactStatus


class ContactStatusResponse(BaseModel):
    supplier_product_id: UUID
    status: ContactStatus
