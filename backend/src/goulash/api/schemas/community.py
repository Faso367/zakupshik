from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Header
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator, model_validator
from pydantic_core import PydanticCustomError

from goulash.api.schemas.catalog import OfferResponse, ProductResponse, SupplierResponse
from goulash.application.community import (
    CandidateDraft,
    ManualContact,
    ManualDelivery,
    ManualLeadTime,
    ManualThreshold,
)
from goulash.domain.phone import phone_href

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$",
        description="A unique key for one submission. Reuse it to retry that submission.",
    ),
]

CategoryName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00]+$")
]
SupplierName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]+$")
]
OptionalText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600, pattern=r"^[^\x00]+$")
]
TerritoryCode = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")]


class CommunityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateCategory(CommunityInput):
    name: CategoryName


class ContactInput(CommunityInput):
    kind: Literal["email", "phone", "website", "form", "text"]
    value: OptionalText

    @model_validator(mode="after")
    def valid_contact(self):
        if self.kind == "email" and (
            self.value.count("@") != 1
            or any(char.isspace() or char in "?&#" for char in self.value)
            or not all(self.value.split("@"))
        ):
            raise ValueError("Invalid email contact")
        if self.kind == "phone" and phone_href(self.value) is None:
            raise PydanticCustomError("invalid_phone", "Enter a full phone number", {"field": "value"})
        if self.kind in ("website", "form"):
            parsed = HttpUrl(self.value)
            if parsed.username is not None or parsed.password is not None:
                raise ValueError("Contact URL cannot include credentials")
            self.value = str(parsed)
        return self


class LeadTimeInput(CommunityInput):
    min: int | None = Field(default=None, ge=0, le=3650)
    max: int | None = Field(default=None, ge=0, le=3650)
    unit: Literal["hour", "day", "business_day"] | None = None
    start: OptionalText | None = None
    end: OptionalText | None = None
    text: OptionalText | None = None

    @model_validator(mode="after")
    def valid_bounds(self):
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("Minimum lead time exceeds maximum")
        if (self.min is not None or self.max is not None) and self.unit is None:
            raise ValueError("A numeric lead time needs a unit")
        return self


class FreeDeliveryInput(CommunityInput):
    value: Decimal = Field(ge=0, max_digits=16, decimal_places=4)
    unit: Literal["RUB", "kg", "t"]
    qualification: OptionalText | None = None


class DeliveryInput(CommunityInput):
    territory_codes: list[TerritoryCode] = Field(default_factory=list, max_length=50)
    method: Literal["supplier", "carrier"] | None = None
    dispatch_location: OptionalText | None = None
    tariff_text: OptionalText | None = None
    lead_time: LeadTimeInput | None = None
    schedule: OptionalText | None = None
    free_delivery_from: FreeDeliveryInput | None = None
    pickup_available: bool | None = None
    pickup_info: OptionalText | None = None

    @field_validator("territory_codes")
    @classmethod
    def normalize_codes(cls, codes: list[str]) -> list[str]:
        if "any" in codes:
            raise ValueError("Choose a specific delivery territory")
        return sorted(set(codes))

    @model_validator(mode="after")
    def valid_pickup(self):
        if self.pickup_available is False and self.pickup_info is not None:
            raise ValueError("Pickup details require pickup to be available")
        return self

    def draft(self) -> ManualDelivery:
        return ManualDelivery(
            territory_codes=tuple(self.territory_codes),
            method=self.method,
            dispatch_location=self.dispatch_location,
            tariff_text=self.tariff_text,
            lead_time=ManualLeadTime(**self.lead_time.model_dump()) if self.lead_time else None,
            schedule=self.schedule,
            free_delivery_from=(
                ManualThreshold(**self.free_delivery_from.model_dump()) if self.free_delivery_from else None
            ),
            pickup_available=self.pickup_available,
            pickup_info=self.pickup_info,
        )


class CreateCandidate(CommunityInput):
    name: SupplierName
    category_id: UUID
    source_url: HttpUrl | None = None
    contact: ContactInput | None = None
    delivery: DeliveryInput | None = None

    @field_validator("source_url")
    @classmethod
    def reject_credentials(cls, url: HttpUrl | None) -> HttpUrl | None:
        if url is not None and (url.username is not None or url.password is not None):
            raise ValueError("Source URL cannot include credentials")
        return url

    def draft(self) -> CandidateDraft:
        return CandidateDraft(
            name=self.name, category_id=self.category_id,
            source_url=str(self.source_url) if self.source_url else None,
            contact=ManualContact(**self.contact.model_dump()) if self.contact else None,
            delivery=self.delivery.draft() if self.delivery else None,
        )


class CandidateResponse(BaseModel):
    supplier: SupplierResponse
    product: ProductResponse
    offer: OfferResponse
    selected: bool
