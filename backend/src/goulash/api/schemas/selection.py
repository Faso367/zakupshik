from pydantic import BaseModel

from goulash.api.schemas.catalog import (
    AssessmentResponse,
    ContactResponse,
    OfferResponse,
    ProductResponse,
    SupplierResponse,
)
from goulash.application.catalog import SelectionView
from goulash.domain.contact_status import ContactStatus


class SelectedOffer(BaseModel):
    product: ProductResponse
    offer: OfferResponse
    contact: ContactResponse | None
    assessment: AssessmentResponse
    comment_count: int
    contact_status: ContactStatus | None
    selected: bool


class SelectionGroup(BaseModel):
    supplier: SupplierResponse
    items: list[SelectedOffer]


class SelectionResponse(BaseModel):
    total_companies: int
    filtered_companies: int
    can_compare: bool
    groups: list[SelectionGroup]

    @classmethod
    def from_view(cls, view: SelectionView) -> "SelectionResponse":
        groups = {}
        for item in view.items:
            row = item.row
            if row.supplier.id not in groups:
                groups[row.supplier.id] = SelectionGroup(
                    supplier=SupplierResponse.model_validate(row.supplier), items=[],
                )
            groups[row.supplier.id].items.append(SelectedOffer(
                product=ProductResponse.model_validate(row.product),
                offer=OfferResponse.from_evaluated(item),
                contact=ContactResponse.model_validate(row.contact) if row.contact else None,
                assessment=AssessmentResponse.from_assessment(item.assessment),
                comment_count=row.comment_count,
                contact_status=item.contact_status,
                selected=True,
            ))
        return cls(
            total_companies=view.total_companies, filtered_companies=view.filtered_companies,
            can_compare=view.can_compare, groups=list(groups.values()),
        )
