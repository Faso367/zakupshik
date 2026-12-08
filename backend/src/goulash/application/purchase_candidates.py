"""Adapt published catalog offers to the inputs of the purchase calculation."""

import json
from collections.abc import Set
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Protocol
from uuid import UUID, uuid5

from goulash.application import catalog
from goulash.domain.eligibility import Eligibility, Territory, assess_zone
from goulash.domain.offers import PriceKind
from goulash.domain.purchase_types import (
    PACKAGE_UNITS,
    PHYSICAL_UNITS,
    Candidate,
    Delivery,
    Method,
    Order,
    Package,
    Price,
    Quantity,
)

_ITEM_UNITS = PHYSICAL_UNITS | PACKAGE_UNITS
_SHIPMENT_UNITS = _ITEM_UNITS | {"rub"}
_METHODS = {"supplier": Method.SUPPLIER, "carrier": Method.EXTERNAL, "pickup": Method.PICKUP}


class PurchaseCatalogReader(Protocol):
    def offers(
        self, *, category_id: UUID, supplier_product_id: UUID | None = None,
    ) -> tuple[catalog.OfferRow, ...]: ...

    def contacts_for_suppliers(self, supplier_ids: Set[UUID]) -> dict[UUID, tuple[catalog.Contact, ...]]: ...


@dataclass(frozen=True)
class PurchaseCandidates:
    candidates_by_item: dict[UUID, tuple[Candidate, ...]]
    offers_by_id: dict[UUID, catalog.OfferRow]
    contacts_by_supplier: dict[UUID, tuple[catalog.Contact, ...]]
    delivery_rules_by_offer: dict[UUID, dict[str, catalog.Delivery]]


def purchase_offer_fingerprints(candidates: PurchaseCandidates, offer_ids: Set[UUID]) -> dict[str, str]:
    """Snapshot the commercial inputs, ignoring changes confined to price provenance."""
    by_id = {candidate.offer_id: candidate for rows in candidates.candidates_by_item.values() for candidate in rows}

    def canonical(value: object) -> object:
        if isinstance(value, Decimal):
            text = format(value, "f")
            return text.rstrip("0").rstrip(".") if "." in text else text
        if isinstance(value, frozenset):
            return sorted(value)
        return str(value)

    fingerprints = {}
    for offer_id in offer_ids & by_id.keys():
        terms = asdict(by_id[offer_id], dict_factory=lambda fields: {
            key: value for key, value in fields if key not in {"observed_on", "evidence"}
        })
        # A warehouse can currently be identified only by its published label.
        terms["warehouse"] = candidates.offers_by_id[offer_id].offer.warehouse
        terms["deliveries"] = sorted(terms["deliveries"], key=lambda rule: (
            rule["method"], rule["scope_key"] or "", rule["option_key"] or "",
        ))
        fingerprints[str(offer_id)] = sha256(json.dumps(terms, default=canonical, sort_keys=True).encode()).hexdigest()
    return fingerprints


def load_purchase_candidates(
    reader: PurchaseCatalogReader, order: Order, *, territory: Territory | None = None,
) -> PurchaseCandidates:
    """Load candidates and display data. Territory is the resolved destination hierarchy."""
    if territory is not None and territory.code != order.destination.territory_code:
        raise ValueError("The resolved territory must match the order destination")

    selections: dict[tuple[UUID, UUID | None], tuple[Candidate, ...]] = {}
    candidates_by_item = {}
    candidates_by_offer: dict[UUID, Candidate] = {}
    offers_by_id: dict[UUID, catalog.OfferRow] = {}
    delivery_rules_by_offer: dict[UUID, dict[str, catalog.Delivery]] = {}
    for item in order.items:
        selection = item.category_id, item.product_id
        if selection not in selections:
            candidates = []
            for row in reader.offers(category_id=item.category_id, supplier_product_id=item.product_id):
                offer_id = row.offer.id
                if offer_id not in candidates_by_offer:
                    options = _delivery_options(row.offer, territory)
                    candidates_by_offer[offer_id] = _candidate(row, tuple(option for option, _ in options.values()))
                    offers_by_id[offer_id] = row
                    delivery_rules_by_offer[offer_id] = {
                        key: rule for key, (_, rule) in options.items() if rule is not None
                    }
                candidates.append(candidates_by_offer[offer_id])
            selections[selection] = tuple(candidates)
        candidates_by_item[item.id] = selections[selection]

    supplier_ids = {row.supplier.id for row in offers_by_id.values()}
    contacts = reader.contacts_for_suppliers(supplier_ids) if supplier_ids else {}
    return PurchaseCandidates(candidates_by_item, offers_by_id, contacts, delivery_rules_by_offer)


def _quantity(
    value: catalog.MinimumOrder | catalog.FreeDelivery | None, allowed_units: Set[str],
) -> Quantity | None:
    if value is None or not value.value.is_finite() or value.value < 0:
        return None
    unit = value.unit.strip().lower()
    return Quantity(value.value, unit) if unit in allowed_units else None


def _amount(value: Decimal | None) -> Decimal | None:
    return value if value is not None and value.is_finite() and value >= 0 else None


def _price(value: catalog.OfferPrice | catalog.Tariff | None) -> Price:
    if value is None:
        return Price()
    evidence = value.evidence
    kind = value.kind
    amount = _amount(value.amount)
    amount_to = _amount(value.amount_to) if kind == PriceKind.RANGE else None
    if kind in (PriceKind.UNKNOWN, PriceKind.ON_REQUEST):
        amount = None
    elif amount is None or (kind == PriceKind.RANGE and (amount_to is None or amount_to < amount)):
        kind, amount, amount_to = PriceKind.UNKNOWN, None, None
    return Price(
        kind=kind,
        amount=amount,
        amount_to=amount_to,
        unit=(value.unit.strip().lower() or None) if value.unit is not None else None,
        currency=value.currency,
        evidence=evidence.url if evidence else None,
        observed_on=evidence.observed_at.date() if evidence else None,
    )


def _coverage(rule: catalog.Delivery, method: Method, territory: Territory | None) -> Eligibility | None:
    zone = rule.zone
    if rule.zone_excluded:
        # A standalone exclusion only limits a verified area.
        if (
            method != Method.PICKUP and zone.source_confirmed and territory is not None
            and rule.territory is not None and rule.territory.contains(territory)
        ):
            return Eligibility.EXCLUDED
        return None
    # For pickup, the buyer's destination does not establish access to the pickup point.
    if territory is None or method == Method.PICKUP or not zone.source_confirmed:
        return Eligibility.CLARIFY
    return assess_zone(zone, territory).status


def _option_key(rule: catalog.Delivery) -> str:
    # The catalog has no verified route UUID. Refreshing unchanged terms preserves this option key.
    terms = asdict(rule, dict_factory=lambda fields: {key: value for key, value in fields if key != "observed_at"})
    return sha256(json.dumps(terms, sort_keys=True, default=str).encode()).hexdigest()


def _delivery_options(
    offer: catalog.Offer, territory: Territory | None,
) -> dict[str, tuple[Delivery, catalog.Delivery | None]]:
    options: dict[str, tuple[Delivery, catalog.Delivery | None]] = {}
    for rule in offer.delivery_rules:
        method = _METHODS.get(rule.method)
        if method is None:
            continue
        coverage = _coverage(rule, method, territory)
        if coverage is None:
            continue
        option_key = _option_key(rule)
        if option_key in options:
            continue
        threshold = rule.free_delivery_from
        free_from = _quantity(threshold, _SHIPMENT_UNITS)
        free_coverage = (
            Eligibility.CLARIFY
            if free_from is not None and threshold is not None and (threshold.qualification or not threshold.evidence)
            else None
        )
        option = Delivery(
            method=method,
            coverage=coverage,
            option_key=option_key,
            tariff=_price(rule.tariff),
            minimum_order=_quantity(rule.minimum_order, _SHIPMENT_UNITS) if not rule.minimum_order_disputed else None,
            free_from=free_from,
            free_coverage=free_coverage,
        )
        options[option_key] = option, rule
    if offer.pickup_available is True and not any(option.method == Method.PICKUP for option, _ in options.values()):
        key = "pickup-declared"
        options[key] = Delivery(method=Method.PICKUP, option_key=key), None
    return options


def _candidate(row: catalog.OfferRow, deliveries: tuple[Delivery, ...]) -> Candidate:
    offer = row.offer
    weight = offer.kg_per_bag
    packages = ()
    if weight is not None and weight.is_finite() and weight > 0:
        packages = (Package("bag", Quantity(weight, "kg")),)
    # Published warehouse labels are local to an offer; equal labels cannot join shipments.
    warehouse = (offer.warehouse or "").strip()
    return Candidate(
        offer_id=offer.id,
        supplier_id=row.supplier.id,
        product_id=row.product.id,
        category_id=row.product.category_id,
        warehouse_id=str(uuid5(offer.id, warehouse)) if warehouse else None,
        sale_unit=None,
        packages=packages,
        minimum=_quantity(offer.minimum_order, _ITEM_UNITS),
        price=_price(offer.price),
        deliveries=deliveries,
    )
