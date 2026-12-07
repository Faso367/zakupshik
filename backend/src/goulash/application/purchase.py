"""Draft order inputs, validation and read models for the purchase workflow."""

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from uuid import UUID


class OrderStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_DELIVERY = "awaiting_delivery"
    RECEIVED = "received"


class UnitDimension(StrEnum):
    MASS = "mass"
    VOLUME = "volume"
    COUNT = "count"
    PACKAGE = "package"


@dataclass(frozen=True)
class PurchaseUnit:
    code: str
    label: str
    dimension: UnitDimension
    decimal_places: int
    base_unit: str | None
    scale_to_base: Decimal | None


@dataclass(frozen=True)
class Destination:
    territory_code: str | None
    address: str | None


@dataclass(frozen=True)
class ItemInput:
    id: UUID | None
    category_id: UUID
    product_id: UUID | None
    description: str | None
    quantity: Decimal
    unit: str


@dataclass(frozen=True)
class Draft:
    destination: Destination
    needed_by: date | None
    items: tuple[ItemInput, ...]


@dataclass(frozen=True)
class OrderItem:
    id: UUID
    category_id: UUID
    product_id: UUID | None
    description: str | None
    quantity: Decimal
    unit: str
    needs_reselection: bool


@dataclass(frozen=True)
class OrderSummary:
    id: UUID
    status: OrderStatus
    revision: int
    created_at: datetime
    updated_at: datetime
    needed_by: date | None
    item_count: int


@dataclass(frozen=True)
class Order(OrderSummary):
    destination: Destination
    items: tuple[OrderItem, ...]


class OrderNotFound(Exception):
    pass


class RevisionConflict(Exception):
    pass


class StatusConflict(Exception):
    pass


class RequestKeyConflict(Exception):
    pass


class DraftErrors(Exception):
    def __init__(self, fields: list[tuple[str, str]]):
        self.fields = fields


def draft_fingerprint(draft: Draft) -> bytes:
    # Hash the normalized request and preserve row order. Trailing zeroes in a
    # decimal and the distinction between omitted and null optional fields do not matter.
    content = [
        draft.destination.territory_code,
        draft.destination.address,
        draft.needed_by.isoformat() if draft.needed_by else None,
        [
            [str(item.category_id), str(item.product_id) if item.product_id else None,
             item.description, format(item.quantity.normalize(), "f"), item.unit]
            for item in draft.items
        ],
    ]
    return sha256(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()).digest()


CatalogSelection = tuple[UUID, UUID | None]


def validate_draft(
    draft: Draft,
    *,
    territory_exists: bool,
    available_selections: set[CatalogSelection],
    unit_precision: dict[str, int],
    previous_selections: dict[UUID, CatalogSelection],
) -> None:
    fields = []
    if not territory_exists:
        fields.append(("destination.territory_code", "unknown_territory"))
    seen = set()
    for index, item in enumerate(draft.items):
        prefix = f"items.{index}"
        previous = previous_selections.get(item.id) if item.id is not None else None
        if item.id is not None:
            if item.id in seen:
                fields.append((f"{prefix}.id", "duplicate_item_id"))
            elif previous is None:
                fields.append((f"{prefix}.id", "unknown_item_id"))
            seen.add(item.id)

        selection = (item.category_id, item.product_id)
        if selection != previous and selection not in available_selections:
            if (item.category_id, None) not in available_selections:
                fields.append((f"{prefix}.category_id", "unknown_category"))
            else:
                fields.append((f"{prefix}.product_id", "product_not_in_category"))

        precision = unit_precision.get(item.unit)
        if precision is None:
            fields.append((f"{prefix}.unit", "unknown_unit"))
        elif item.quantity != round(item.quantity, precision):
            code = "whole_quantity_required" if precision == 0 else "invalid_unit_precision"
            fields.append((f"{prefix}.quantity", code))

    if fields:
        raise DraftErrors(fields)
