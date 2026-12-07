"""Pure purchase calculation, with prices and availability scoped to each offer.

BZ04 imports calculate from this module and input/output dataclasses from
goulash.domain.purchase_types (Eligibility and PriceKind retain their catalog enums).
Pass one current Candidate per offer per requested item. Delivery.coverage must
already be assessed against Order.destination. A verified scope_key identifies a
route and rule scope, not a company. Warehouse keys must identify actual warehouses.
Money thresholds use the RUB merchandise subtotal including applicable VAT.
Tariff units are "trip", "km" or the physical/packaging quantity codes. A None
offer minimum, stock or sales unit means unknown. A null price is Price() while
known free delivery is a RUB fixed tariff of zero per trip.

Persist quote targets from Allocation.target and Shipment.target, including the
original shipment method, and pass the latest response per target on recalculation.
IDs are deterministic within calculations. Snapshots, ownership, revision checks
and enrichment by UUID belong to the caller.

Allocation.quantity is in the requested unit; Allocation.target.quantity retains
the actual sales unit. Costs and totals are Decimal RUB. Cost.amount is confirmed,
whereas bounds/estimates and absent values are separate. A cash amount can be known
even on a partial variant. Use statuses and search_complete independently: a
partial variant cannot win, and a complete variant may only be the best one found.
"""

from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import product
from math import ceil, floor
from uuid import NAMESPACE_URL, UUID, uuid5

from goulash.domain.eligibility import Eligibility
from goulash.domain.offers import PriceKind
from goulash.domain.purchase_cost import convert, decimal_value, gross_multiplier, price_cost, unit_ratio, upper_date
from goulash.domain.purchase_search import Part, Search, plans, prepare
from goulash.domain.purchase_types import (
    Allocation,
    Availability,
    Basis,
    Calculation,
    Candidate,
    Cost,
    Delivery,
    ItemCoverage,
    ItemQuote,
    ItemTarget,
    Method,
    Order,
    Price,
    Quantity,
    Reason,
    Shipment,
    ShipmentQuote,
    ShipmentTarget,
    Status,
    Variant,
)

_ZERO = Decimal(0)
_ONE = Fraction(1)
_UNSPECIFIED_DELIVERY = Delivery(method=Method.SUPPLIER)
_NON_BLOCKING = {Reason.AVAILABILITY_UNKNOWN, Reason.OVERAGE_CONFIRMATION_REQUIRED}


def _item_target(order: Order, part: Part) -> ItemTarget:
    row = part.offer.candidate
    return ItemTarget(
        order.id, order.destination, part.need.id, part.need.quantity, part.need.category_id, part.need.product_id,
        row.offer_id, row.supplier_id, row.product_id, row.warehouse_id,
        Quantity(decimal_value(part.amount), row.sale_unit), tuple(sorted(row.packages, key=lambda p: p.unit)),
    )


def _quote_scope_matches(
    target: ItemTarget | ShipmentTarget,
    current: Mapping[tuple[UUID, UUID], ItemTarget],
    candidates: Mapping[UUID, Candidate],
) -> bool:
    if isinstance(target, ItemTarget):
        baseline = current.get((target.item_id, target.offer_id))
        return baseline is not None and replace(baseline, quantity=target.quantity) == target and (
            baseline.quantity.unit == target.quantity.unit
        )
    return all(
        _quote_scope_matches(item, current, candidates)
        and any(
            (delivery.method, delivery.scope_key, delivery.option_key) ==
            (target.method, target.scope_key, target.option_key)
            and delivery.coverage != Eligibility.EXCLUDED
            for delivery in candidates[item.offer_id].deliveries or (_UNSPECIFIED_DELIVERY,)
        )
        for item in target.allocations
    )


def _id(*parts: object) -> UUID:
    return uuid5(NAMESPACE_URL, "goulash:purchase:" + repr(parts))


def _item_id(target: ItemTarget) -> UUID:
    amount = Fraction(target.quantity.value)
    return _id(target.order_id, target.item_id, target.offer_id, str(amount), target.quantity.unit)


def _terms(delivery: Delivery) -> Delivery:
    tariff = replace(delivery.tariff, evidence=None, observed_on=None)
    return replace(delivery, tariff=tariff)


def _shipment_groups(parts: tuple[Part, ...], deliveries: tuple[Delivery, ...]) -> dict:
    groups = defaultdict(list)
    for index, (part, delivery) in enumerate(zip(parts, deliveries, strict=True)):
        row = part.offer.candidate
        key = (index,)
        if row.warehouse_id and delivery.scope_key and delivery.coverage == Eligibility.MATCH:
            key = row.supplier_id, row.warehouse_id, _terms(delivery)
        groups[key].append((part, delivery))
    return groups


def _threshold(rule: Quantity, members: tuple[ItemTarget, ...], costs: tuple[Cost, ...]) -> bool | None:
    if not rule.value:
        return True
    if rule.unit == "rub":
        values = tuple(cost.amount for cost in costs)
    else:
        values = tuple(convert(member.quantity, rule.unit, member.packages) for member in members)
    known = sum(value for value in values if value is not None)
    if known >= rule.value:
        return True
    if any(value is None for value in values):
        return None
    return False


def _delivery_count(tariff: Price, distance: Decimal | None, members: tuple[ItemTarget, ...]) -> Fraction | None:
    if tariff.unit == "trip":
        return _ONE
    if tariff.unit == "km":
        return Fraction(distance) if distance is not None else None
    if tariff.unit is None:
        return None
    values = tuple(convert(member.quantity, tariff.unit, member.packages) for member in members)
    if any(value is None for value in values):
        return None
    return sum(values, Fraction(0))


def _shipment(
    target: ShipmentTarget,
    shipment_id: UUID,
    delivery: Delivery,
    costs: tuple[Cost, ...],
    quote: ShipmentQuote | None,
    order: Order,
    calculated_on: date,
) -> Shipment:
    members = target.allocations
    first = members[0]
    method, coverage, tariff, arrives = delivery.method, delivery.coverage, delivery.tariff, delivery.arrives_by
    minimum_order, free_from = delivery.minimum_order, delivery.free_from
    if arrives is None and delivery.lead_time is not None:
        end = "pickup_ready" if method == Method.PICKUP else "delivery"
        if delivery.lead_time.ends_at == end:
            arrives = upper_date(delivery.lead_time, calculated_on)
    if quote is not None:
        method = quote.method or method
        coverage = quote.coverage or coverage
        if quote.tariff is not None:
            tariff = replace(quote.tariff, basis=Basis.QUOTED)
        if quote.method is not None:
            # A supplier's promise and published rate do not transfer to an external trip.
            arrives = None
            minimum_order, free_from = None, None
            if quote.tariff is None:
                tariff = Price()
        arrives = quote.arrives_by or arrives

    reasons = []
    if coverage != Eligibility.MATCH:
        reasons.append(Reason.ZONE_EXCLUDED if coverage == Eligibility.EXCLUDED else Reason.ZONE_UNKNOWN)
    # A priced trip confirmed for the address does not need a catalog warehouse ID.
    delivery_confirmed = (method != Method.PICKUP and quote is not None and quote.tariff is not None
                          and quote.coverage == Eligibility.MATCH)
    if first.warehouse_id is None and not delivery_confirmed:
        reasons.append(Reason.WAREHOUSE_UNKNOWN)
    if minimum_order is not None:
        minimum_met = _threshold(minimum_order, members, costs)
        if minimum_met is not True:
            reasons.append(Reason.THRESHOLD_UNKNOWN if minimum_met is None else Reason.MIN_ORDER)

    free = False
    if free_from is not None and coverage == Eligibility.MATCH and tariff.basis != Basis.QUOTED:
        free_coverage = delivery.free_coverage or delivery.coverage
        if method == delivery.method and free_coverage != Eligibility.EXCLUDED:
            free = _threshold(free_from, members, costs)
            if free and free_coverage != Eligibility.MATCH:
                free = None
    if coverage != Eligibility.MATCH:
        cost = Cost()
        if tariff.kind in (PriceKind.UNKNOWN, PriceKind.ON_REQUEST):
            reasons.append(Reason.DELIVERY_ON_REQUEST if tariff.kind == PriceKind.ON_REQUEST
                           else Reason.DELIVERY_UNKNOWN)
    elif free is True:
        cost = Cost(_ZERO, _ZERO, _ZERO)
    else:
        count = _delivery_count(tariff, delivery.distance_km, members)
        cost, cost_reasons = price_cost(tariff, count, delivery=True)
        reasons.extend(cost_reasons)
        if free is None and cost.amount != _ZERO:
            # The applicable charge could be zero or the paid rate.
            reasons.append(Reason.THRESHOLD_UNKNOWN)
            cost = Cost(lower=_ZERO, upper=cost.upper)
    if order.needed_by is not None:
        if arrives is None:
            reasons.append(Reason.DEADLINE_UNKNOWN)
        elif arrives > order.needed_by:
            reasons.append(Reason.DEADLINE_MISSED)
    return Shipment(shipment_id, target, first.supplier_id, first.warehouse_id, method,
                    coverage, tariff, cost, arrives, minimum_order, free_from,
                    free is True, tuple(reasons))


def _totals(costs: tuple[Cost, ...]) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    amounts = tuple(cost.amount for cost in costs if cost.amount is not None)
    lower = tuple(cost.lower for cost in costs if cost.lower is not None)
    upper = tuple(cost.upper for cost in costs if cost.upper is not None)
    return (
        sum(amounts, _ZERO) if amounts else None,
        sum(lower, _ZERO) if lower else None,
        sum(upper, _ZERO) if costs and len(upper) == len(costs) else None,
    )


def _variant(
    order: Order,
    parts: tuple[Part, ...],
    deliveries: tuple[Delivery, ...],
    item_quotes: Mapping[ItemTarget, ItemQuote],
    shipment_quotes: Mapping[ShipmentTarget, ShipmentQuote],
    calculated_on: date,
    matched: set[ItemTarget | ShipmentTarget],
) -> Variant:
    shipments = []
    allocations = []
    coverage = defaultdict(Fraction)
    for group in _shipment_groups(parts, deliveries).values():
        group.sort(key=lambda member: (member[0].need.id, member[0].offer.candidate.offer_id))
        members = tuple(_item_target(order, part) for part, _ in group)
        delivery = group[0][1]
        target = ShipmentTarget(delivery.method, delivery.scope_key, delivery.option_key, members)
        shipment_id = _id(delivery.method.value, delivery.scope_key, delivery.option_key, tuple(map(_item_id, members)))
        costs = []
        for (part, _), item_target in zip(group, members, strict=True):
            candidate = part.offer.candidate
            reasons = list(part.offer.reasons)
            quote = item_quotes.get(item_target)
            price = candidate.price
            if quote is not None:
                matched.add(item_target)
                if quote.price is not None:
                    price = replace(quote.price, basis=Basis.QUOTED)
                if quote.availability_confirmed and Reason.AVAILABILITY_UNKNOWN in reasons:
                    reasons.remove(Reason.AVAILABILITY_UNKNOWN)
            count = convert(item_target.quantity, price.unit, candidate.packages) if price.unit else None
            cost, cost_reasons = price_cost(price, count)
            costs.append(cost)
            coverage[part.need.id] += part.covered
            allocations.append(Allocation(
                _item_id(item_target), item_target, shipment_id,
                Quantity(decimal_value(part.covered), part.need.quantity.unit), price, cost,
                Availability.UNKNOWN if Reason.AVAILABILITY_UNKNOWN in reasons else Availability.CONFIRMED,
                (*reasons, *cost_reasons),
            ))
        quote = shipment_quotes.get(target)
        if quote is not None:
            matched.add(target)
        shipments.append(_shipment(target, shipment_id, delivery, tuple(costs), quote, order, calculated_on))
    shipments.sort(key=lambda shipment: shipment.id)
    allocations.sort(key=lambda allocation: (allocation.target.item_id, allocation.id))
    items = tuple(
        ItemCoverage(need.id, need.quantity, Quantity(decimal_value(coverage[need.id]), need.quantity.unit))
        for need in order.items
    )
    surplus = tuple(item for item in items if item.surplus.value > 0)
    reasons = {reason for member in (*allocations, *shipments) for reason in member.reasons}
    if any(item.purchased.value < item.requested.value for item in items):
        reasons.add(Reason.QUANTITY_UNCOVERED)
    if surplus:
        reasons.add(Reason.OVERAGE_CONFIRMATION_REQUIRED)
    known, lower, upper = _totals(tuple(member.cost for member in (*allocations, *shipments)))
    if Reason.QUANTITY_UNCOVERED in reasons:
        upper = None
    complete = not (reasons - _NON_BLOCKING) and known is not None
    return Variant(
        _id(order.id, tuple(s.id for s in shipments)), Status.COMPLETE if complete else Status.PARTIAL,
        tuple(allocations), tuple(shipments), items, known, known if complete else None, lower, upper,
        surplus, tuple(sorted(reasons)),
    )


def _rank(variant: Variant) -> tuple:
    if variant.total is not None:
        return (0, variant.total, len(variant.shipments), variant.id)
    missing = sum(
        max(Fraction(0), 1 - Fraction(item.purchased.value) / Fraction(item.requested.value))
        for item in variant.coverage
    )
    return (1, missing, len(set(variant.reasons) - _NON_BLOCKING), len(variant.shipments), variant.id)


def _quantity_at_shipment_minimum(
    rule: Quantity, part: Part, others: tuple[Allocation, ...],
) -> Fraction | None:
    candidate = part.offer.candidate
    if rule.unit != "rub":
        quantities = tuple(convert(row.target.quantity, rule.unit, row.target.packages) for row in others)
        ratio = unit_ratio(candidate.sale_unit, rule.unit, candidate.packages)
        if not ratio or any(value is None for value in quantities):
            return None
        return (Fraction(rule.value) - sum(quantities)) / ratio

    price = candidate.price
    if price.kind != PriceKind.FIXED or not price.amount or price.currency != "RUB" or not price.unit:
        return None
    ratio = unit_ratio(candidate.sale_unit, price.unit, candidate.packages)
    factor = gross_multiplier(price)
    if not ratio or factor is None or any(row.cost.amount is None for row in others):
        return None
    remaining = Fraction(rule.value) - sum(Fraction(row.cost.amount) for row in others)
    # The smallest pre-rounding subtotal that rounds to the required number of kopecks.
    before_rounding = Fraction(ceil(remaining * 100), 100) - Fraction(1, 200)
    return before_rounding / (Fraction(price.amount) * ratio * factor)


def _minimum_quantities(
    target: Fraction,
    part: Part,
    parts: tuple[Part, ...],
    search: Search,
    can_share: bool,
) -> Iterator[Fraction]:
    offer = part.offer
    step = offer.step
    if step is None:
        # A continuous quantity may require a recurring fractional value.
        # Sample at the draft contract's six decimal places in that case.
        try:
            decimal_value(target)
        except ArithmeticError:
            search.sampled = True
            step = Fraction(1, 1_000_000)
        if can_share:
            search.sampled = True
    minimum = max(target, offer.minimum)
    biggest = ceil(minimum / step) * step if step is not None else minimum
    if offer.stock is not None:
        stock = offer.stock - sum(member.amount for member in parts
                                  if member is not part and member.offer.candidate.offer_id == offer.candidate.offer_id)
        after_stock = floor(stock / step) * step if step is not None else stock
        biggest = min(biggest, after_stock)
    if biggest <= part.amount or biggest < offer.minimum or (biggest < target and not can_share):
        return
    if step is None or not can_share:
        yield biggest
    else:
        lowest = max(ceil(offer.minimum / step), floor(part.amount / step) + 1)
        yield from (units * step for units in range(floor(biggest / step), lowest - 1, -1))


def _minimum_additions(
    variant: Variant,
    parts: tuple[Part, ...],
    deliveries: tuple[Delivery, ...],
    route_options: Mapping[tuple[UUID, UUID, str, Delivery], list[tuple[Part, Delivery]]],
    search: Search,
    start: int,
) -> Iterator[tuple[int, tuple[Part, ...], tuple[Delivery, ...]]]:
    shipments = {
        shipment.id: shipment for shipment in variant.shipments
        if Reason.MIN_ORDER in shipment.reasons and shipment.coverage == Eligibility.MATCH
    }
    if not shipments:
        return
    rows_by_part = {(row.target.item_id, row.target.offer_id): row for row in variant.allocations}
    for shipment in shipments.values():
        members = tuple(
            (index, part, rows_by_part[part.need.id, part.offer.candidate.offer_id])
            for index, part in enumerate(parts)
            if rows_by_part[part.need.id, part.offer.candidate.offer_id].shipment_id == shipment.id
        )
        delivery = deliveries[members[0][0]]
        rule = shipment.minimum_order
        extras = {}
        if rule is None:
            continue
        if delivery.scope_key and shipment.warehouse_id:
            for _, part, _ in members:
                key = part.need.id, shipment.supplier_id, shipment.warehouse_id, _terms(delivery)
                for option, option_delivery in route_options.get(key, ()):
                    offer_id = option.offer.candidate.offer_id
                    if (part.need.id, offer_id) not in rows_by_part and part.same_pack_as(option):
                        extras[part.need.id, offer_id] = option, option_delivery

        for index, part, row in members:
            if index < start:
                continue
            others = tuple(member for _, _, member in members if member.id != row.id)
            target = _quantity_at_shipment_minimum(rule, part, others)
            if target is None or target <= part.amount:
                continue
            can_share = bool(extras) or members[-1][0] > index
            for quantity in _minimum_quantities(target, part, parts, search, can_share):
                if not search.visit():
                    return
                yield index + 1, (*parts[:index], replace(part, amount=quantity), *parts[index + 1:]), deliveries

        for extra, extra_delivery in extras.values():
            others = tuple(row for _, _, row in members)
            target = _quantity_at_shipment_minimum(rule, extra, others)
            if target is None or target <= 0:
                continue
            can_share = len(extras) > 1 or any(index >= start for index, _, _ in members)
            for quantity in _minimum_quantities(target, extra, parts, search, can_share):
                if not search.visit():
                    return
                # Appending a new offer can make top-ups of the original lines useful again.
                yield 0, (*parts, replace(extra, amount=quantity)), (*deliveries, extra_delivery)


def calculate(
    order: Order,
    candidates_by_item: Mapping[UUID, tuple[Candidate, ...]],
    *,
    calculated_on: date,
    item_quotes: tuple[ItemQuote, ...] = (),
    shipment_quotes: tuple[ShipmentQuote, ...] = (),
    max_states: int = 2_000,
    max_variants_per_group: int = 8,
) -> Calculation:
    """Search discrete sale steps, retain ranked variants and report search limits.

    The output cap is per (coverage/surplus group, status) and does not stop the
    search. Without explicit sale steps, flexible offers can fill an exact
    remainder; a split sampled across several flexible offers is not exhaustive.
    An incomplete search can return the best complete variant found so far.
    """
    if max_states < 1 or max_variants_per_group < 1:
        raise ValueError("Search and output limits must be positive")
    if len({item.id for item in order.items}) != len(order.items):
        raise ValueError("Duplicate purchase item ID")

    # Work in a private Decimal context, independent of the caller's rounding mode.
    with localcontext(prec=80):
        prepared = tuple(prepare(need, candidates_by_item.get(need.id, ())) for need in order.items)
        canonical = {}
        for offers, _ in prepared:
            for offer in offers:
                row = offer.candidate
                if canonical.setdefault(row.offer_id, row) != row:
                    raise ValueError("An offer must have the same terms across purchase items")

        search = Search(max_states)
        used = defaultdict(Fraction)
        retained = defaultdict(dict)
        highest = {}
        matched: set[ItemTarget | ShipmentTarget] = set()
        item_by_target = {quote.target: quote for quote in item_quotes}
        shipment_by_target = {quote.target: quote for quote in shipment_quotes}
        route_options = defaultdict(list)
        for need, (offers, _) in zip(order.items, prepared, strict=True):
            for offer in offers:
                row = offer.candidate
                for delivery in row.deliveries:
                    if row.warehouse_id and delivery.scope_key and delivery.coverage == Eligibility.MATCH:
                        key = need.id, row.supplier_id, row.warehouse_id, _terms(delivery)
                        route_options[key].append((Part(need, offer, Fraction(0)), delivery))

        def evaluate(
            parts: tuple[Part, ...], deliveries: tuple[Delivery, ...], repair_from: int | None = None,
        ) -> None:
            if not search.visit():
                return
            variant = _variant(order, parts, deliveries, item_by_target, shipment_by_target, calculated_on, matched)
            missing = Reason.QUANTITY_UNCOVERED in variant.reasons
            for item in variant.coverage:
                previous = highest.get(item.item_id)
                if previous is None or item.purchased.value > previous.purchased.value:
                    highest[item.item_id] = item
            if repair_from is None or Reason.MIN_ORDER not in variant.reasons:
                bucket = retained[missing, bool(variant.surplus), variant.status]
                bucket[variant.id] = variant
                if len(bucket) > max_variants_per_group:
                    del bucket[max(bucket, key=lambda key: _rank(bucket[key]))]
            if not missing:
                for next_index, increased, routes in _minimum_additions(
                    variant, parts, deliveries, route_options, search, repair_from or 0,
                ):
                    evaluate(increased, routes, next_index)
                    if search.truncated:
                        return

        def explore(index: int, parts: tuple[Part, ...]) -> None:
            if index < len(order.items):
                for plan in plans(order.items[index], prepared[index][0], used, search):
                    for part in plan:
                        used[part.offer.candidate.offer_id] += part.amount
                    explore(index + 1, (*parts, *plan))
                    for part in plan:
                        used[part.offer.candidate.offer_id] -= part.amount
                    if search.truncated:
                        break
                return
            if not parts:
                return
            choices = tuple(
                tuple(d for d in part.offer.candidate.deliveries if d.coverage != Eligibility.EXCLUDED)
                or (_UNSPECIFIED_DELIVERY,)
                for part in parts
            )
            for deliveries in product(*choices):
                evaluate(parts, deliveries)
                if search.truncated:
                    return

        explore(0, ())
        variants = tuple(sorted((v for bucket in retained.values() for v in bucket.values()), key=_rank))
        complete = not (search.truncated or search.sampled)
        coverage = tuple(
            highest.get(need.id, ItemCoverage(need.id, need.quantity, Quantity(_ZERO, need.quantity.unit)))
            for need in order.items
        )
        uncovered = tuple(item for item in coverage if item.purchased.value < item.requested.value)
        current = {
            (need.id, offer.candidate.offer_id): _item_target(order, Part(need, offer, Fraction(0)))
            for need, (offers, _) in zip(order.items, prepared, strict=True)
            for offer in offers
        } if (item_quotes or shipment_quotes) and not complete else {}
        return Calculation(
            variants,
            next((variant.id for variant in variants if variant.status == Status.COMPLETE), None),
            complete,
            search.states,
            uncovered,
            tuple(issue for _, issues in prepared for issue in issues),
            tuple(
                target for target in (*item_by_target, *shipment_by_target)
                if target not in matched and (complete or not _quote_scope_matches(target, current, canonical))
            ),
        )
