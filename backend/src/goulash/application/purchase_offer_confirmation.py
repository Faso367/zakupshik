"""Apply order-scoped supplier facts before an offer can produce allocations."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from fractions import Fraction
from uuid import UUID

from goulash.domain.purchase_cost import convert
from goulash.domain.purchase_types import (
    PACKAGE_UNITS,
    PHYSICAL_UNITS,
    Candidate,
    Destination,
    Need,
    Order,
    Package,
    Quantity,
)


def _validate_packages(packages: tuple[Package, ...]) -> None:
    if not isinstance(packages, tuple) or any(not isinstance(package, Package) for package in packages):
        raise ValueError("Expected a tuple of known packages")
    if len({package.unit for package in packages}) != len(packages):
        raise ValueError("Duplicate package unit")


@dataclass(frozen=True, slots=True, kw_only=True)
class OfferConfirmationTarget:
    order_id: UUID
    destination: Destination
    item_id: UUID
    requested: Quantity
    category_id: UUID
    requested_product_id: UUID | None
    offer_id: UUID
    supplier_id: UUID
    product_id: UUID
    warehouse_id: str | None
    catalog_packages: tuple[Package, ...]

    def __post_init__(self) -> None:
        ids = (self.order_id, self.item_id, self.category_id, self.offer_id, self.supplier_id, self.product_id)
        if any(not isinstance(value, UUID) for value in ids):
            raise ValueError("Expected UUIDs for the order, item and offer identities")
        if not isinstance(self.destination, Destination) or not isinstance(self.requested, Quantity):
            raise ValueError("Expected a destination and requested quantity")
        Need(self.item_id, self.category_id, self.requested, self.requested_product_id)
        if self.requested_product_id is not None and self.requested_product_id != self.product_id:
            raise ValueError("The offer must belong to the requested product")
        _validate_packages(self.catalog_packages)
        object.__setattr__(self, "catalog_packages", tuple(sorted(self.catalog_packages, key=lambda p: p.unit)))


@dataclass(frozen=True, slots=True, kw_only=True)
class OfferConfirmation:
    target: OfferConfirmationTarget
    sale_unit: str
    sale_step: Decimal | None = None  # In sale_unit.
    minimum: Decimal | None = None  # In sale_unit. Zero means no minimum.
    stock: Decimal | None = None  # Total available for this offer, in sale_unit.
    packages: tuple[Package, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.target, OfferConfirmationTarget):
            raise ValueError("Expected an offer confirmation target")
        if self.sale_unit not in (PHYSICAL_UNITS | PACKAGE_UNITS):
            raise ValueError("Unknown sales unit")
        for field, value in (("sale_step", self.sale_step), ("minimum", self.minimum), ("stock", self.stock)):
            if value is None:
                continue
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError(f"{field} must be a finite nonnegative Decimal")
            if field == "sale_step" and not value:
                raise ValueError("sale_step must be positive")
            if self.sale_unit in (PACKAGE_UNITS | {"piece"}) and value != value.to_integral_value():
                raise ValueError(f"{field} must use whole pieces or packages")
        _validate_packages(self.packages)
        object.__setattr__(self, "packages", tuple(sorted(self.packages, key=lambda p: p.unit)))


def _matches_item(item: Need, candidate: Candidate) -> bool:
    return candidate.category_id == item.category_id and item.product_id in (None, candidate.product_id)


def _target(order: Order, item: Need, candidate: Candidate) -> OfferConfirmationTarget:
    return OfferConfirmationTarget(
        order_id=order.id,
        destination=order.destination,
        item_id=item.id,
        requested=item.quantity,
        category_id=item.category_id,
        requested_product_id=item.product_id,
        offer_id=candidate.offer_id,
        supplier_id=candidate.supplier_id,
        product_id=candidate.product_id,
        warehouse_id=candidate.warehouse_id,
        catalog_packages=candidate.packages,
    )


def offer_confirmation_target(order: Order, item: Need, candidate: Candidate) -> OfferConfirmationTarget:
    """Stamp a target from the current order and the original catalog candidate."""
    if item not in order.items or not _matches_item(item, candidate) or candidate.sale_unit is not None:
        raise ValueError("Expected an order item and its matching offer with an unknown sales unit")
    return _target(order, item, candidate)


def _enrich(candidate: Candidate, confirmation: OfferConfirmation) -> Candidate | None:
    packages = {package.unit: package for package in candidate.packages}
    for package in confirmation.packages:
        if packages.setdefault(package.unit, package) != package:
            return None
    known_packages = tuple(sorted(packages.values(), key=lambda p: p.unit))

    step = candidate.sale_step
    if confirmation.sale_step is not None:
        if step is not None and step != confirmation.sale_step:
            return None
        step = confirmation.sale_step
    if step is not None and confirmation.sale_unit in (PACKAGE_UNITS | {"piece"}):
        if step != step.to_integral_value():
            return None

    minimum, stock = candidate.minimum, candidate.stock
    unit = confirmation.sale_unit
    # Match the calculation's precision when comparing quantities across units.
    with localcontext(prec=80):
        if minimum is not None and confirmation.minimum is not None:
            catalog_minimum = convert(minimum, unit, known_packages)
            if catalog_minimum is None and minimum.value == confirmation.minimum == 0:
                # Both sources say there is no minimum, regardless of packaging.
                minimum = Quantity(confirmation.minimum, unit)
            elif catalog_minimum != Fraction(confirmation.minimum):
                return None
        if stock is not None:
            available = convert(stock, unit, known_packages)
            if available is None or (confirmation.stock is not None and available != Fraction(confirmation.stock)):
                return None
    if minimum is None and confirmation.minimum is not None:
        minimum = Quantity(confirmation.minimum, unit)
    if stock is None and confirmation.stock is not None:
        stock = Quantity(confirmation.stock, unit)

    return replace(candidate, sale_unit=unit, sale_step=step, minimum=minimum, stock=stock, packages=known_packages)


def apply_offer_confirmations(
    order: Order,
    candidates_by_item: Mapping[UUID, tuple[Candidate, ...]],
    confirmations: Iterable[OfferConfirmation],
) -> dict[UUID, tuple[Candidate, ...]]:
    """Return candidates for calculate, keeping one set of sale terms and stock per offer.

    An offer shared by several matching items requires the same resulting terms
    from a current confirmation for every such item. Stale and conflicting answers
    leave the source candidate in place, so calculate can still report the issue.
    """
    by_target: dict[OfferConfirmationTarget, set[OfferConfirmation]] = defaultdict(set)
    for confirmation in confirmations:
        if confirmation.target.order_id == order.id and confirmation.target.destination == order.destination:
            by_target[confirmation.target].add(confirmation)
    if not by_target:
        return dict(candidates_by_item)

    targeted_offers = {target.offer_id for target in by_target}
    by_offer: dict[UUID, list[tuple[Need, Candidate]]] = defaultdict(list)
    for item in order.items:
        for candidate in candidates_by_item.get(item.id, ()):
            if candidate.offer_id in targeted_offers and _matches_item(item, candidate):
                by_offer[candidate.offer_id].append((item, candidate))

    replacements: dict[tuple[UUID, UUID], Candidate] = {}
    for offer_id, entries in by_offer.items():
        source = entries[0][1]
        if source.sale_unit is not None or any(candidate != source for _, candidate in entries):
            continue
        canonical = None
        for item, candidate in entries:
            answers = by_target.get(_target(order, item, candidate))
            if not answers or len(answers) != 1:
                break
            enriched = _enrich(source, next(iter(answers)))
            if enriched is None or (canonical is not None and enriched != canonical):
                break
            canonical = enriched
        else:
            assert canonical is not None
            replacements.update(((item.id, offer_id), canonical) for item, _ in entries)

    return {
        item_id: tuple(replacements.get((item_id, candidate.offer_id), candidate) for candidate in candidates)
        for item_id, candidates in candidates_by_item.items()
    }
