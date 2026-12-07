"""Bounded search for allocations in each offer's own sales units."""

from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor, gcd, lcm
from uuid import UUID

from goulash.domain.eligibility import Eligibility
from goulash.domain.purchase_cost import convert, unit_ratio
from goulash.domain.purchase_types import Candidate, ItemIssue, Need, PACKAGE_UNITS, Reason

_ONE = Fraction(1)


@dataclass(slots=True)
class Search:
    limit: int
    states: int = 0
    truncated: bool = False
    sampled: bool = False

    def visit(self) -> bool:
        if self.states == self.limit:
            self.truncated = True
            return False
        self.states += 1
        return True


@dataclass(frozen=True, slots=True)
class _Offer:
    candidate: Candidate
    ratio: Fraction  # Requested quantity represented by one sales unit.
    minimum: Fraction
    stock: Fraction | None  # In sales units.
    step: Fraction | None
    reasons: tuple[Reason, ...]

    def bounds(self, demand: Fraction, used: Fraction) -> tuple[Fraction, Fraction]:
        minimum = self.minimum
        if self.step is None:
            cap = max(demand / self.ratio, minimum)
            return minimum, min(cap, self.stock - used) if self.stock is not None else cap
        minimum = max(1, ceil(minimum / self.step)) * self.step
        cap = max(minimum, ceil(demand / (self.ratio * self.step)) * self.step)
        if self.stock is not None:
            cap = min(cap, floor((self.stock - used) / self.step) * self.step)
        return minimum, cap


@dataclass(frozen=True, slots=True)
class Part:
    need: Need
    offer: _Offer
    amount: Fraction  # In sales units.

    @property
    def covered(self) -> Fraction:
        return self.amount * self.offer.ratio

    def same_pack_as(self, other: "Part") -> bool:
        return _package_key(self.need, self.offer) == _package_key(other.need, other.offer)


def _package_key(need: Need, offer: _Offer) -> tuple:
    if need.quantity.unit not in PACKAGE_UNITS:
        return ()
    package = next((p for p in offer.candidate.packages if p.unit == need.quantity.unit), None)
    if package is None:
        return (offer.candidate.offer_id,)
    for unit in ("kg", "l", "piece"):
        contents = convert(package.content, unit, ())
        if contents is not None:
            return unit, contents
    raise AssertionError("Package content must have a physical dimension")


def prepare(need: Need, candidates: tuple[Candidate, ...]) -> tuple[tuple[_Offer, ...], tuple[ItemIssue, ...]]:
    options = []
    issues = []
    seen = set()
    for candidate in sorted(candidates, key=lambda row: row.offer_id):
        if candidate.category_id != need.category_id or (
            need.product_id is not None and candidate.product_id != need.product_id
        ):
            continue
        if candidate.offer_id in seen:
            raise ValueError("Duplicate candidate for a purchase item")
        seen.add(candidate.offer_id)
        if candidate.deliveries and all(d.coverage == Eligibility.EXCLUDED for d in candidate.deliveries):
            issues.append(ItemIssue(need.id, Reason.ZONE_EXCLUDED, candidate.offer_id))
            continue
        if candidate.sale_unit is None:
            issues.append(ItemIssue(need.id, Reason.SALE_UNIT_UNKNOWN, candidate.offer_id))
            continue
        ratio = unit_ratio(candidate.sale_unit, need.quantity.unit, candidate.packages)
        packages = {p.unit for p in candidate.packages}
        package_unknown = bool({candidate.sale_unit, need.quantity.unit} & (PACKAGE_UNITS - packages))
        different_packages = (
            need.quantity.unit in PACKAGE_UNITS and candidate.sale_unit in PACKAGE_UNITS
            and candidate.sale_unit != need.quantity.unit
        )
        if ratio is None or different_packages:
            reason = Reason.PACKAGE_UNKNOWN if package_unknown else Reason.UNIT_INCOMPATIBLE
            issues.append(ItemIssue(need.id, reason, candidate.offer_id))
            continue

        minimum = convert(candidate.minimum, candidate.sale_unit, candidate.packages) if (
            candidate.minimum is not None
        ) else None
        stock = convert(candidate.stock, candidate.sale_unit, candidate.packages) if (
            candidate.stock is not None
        ) else None
        step = Fraction(candidate.sale_step) if candidate.sale_step is not None else None
        if step is None and candidate.sale_unit in (PACKAGE_UNITS | {"piece"}):
            step = _ONE
        if need.quantity.unit in PACKAGE_UNITS and candidate.sale_unit != need.quantity.unit:
            whole_package = 1 / ratio
            step = whole_package if step is None else Fraction(
                lcm(step.numerator, whole_package.numerator), gcd(step.denominator, whole_package.denominator)
            )
        reasons = []
        if package_unknown:
            reasons.append(Reason.PACKAGE_UNKNOWN)
        if minimum is None:
            reasons.append(Reason.MINIMUM_UNKNOWN)
        if minimum is not None and minimum * ratio > Fraction(need.quantity.value):
            issues.append(ItemIssue(need.id, Reason.MIN_ORDER, candidate.offer_id, candidate.minimum))
        smallest_sale = (
            max(1, ceil((minimum or Fraction(0)) / step)) * step if step is not None else minimum or Fraction(0)
        )
        if stock is not None and (stock * ratio < Fraction(need.quantity.value) or stock < smallest_sale):
            issues.append(ItemIssue(need.id, Reason.INSUFFICIENT_STOCK, candidate.offer_id, candidate.stock))
        if stock == 0 or (stock is not None and stock < smallest_sale):
            continue
        if stock is None:
            reasons.append(Reason.AVAILABILITY_UNKNOWN)
        options.append(_Offer(candidate, ratio, minimum or Fraction(0), stock, step, tuple(reasons)))
    if not options and not issues:
        issues.append(ItemIssue(need.id, Reason.NO_OFFER))
    return tuple(options), tuple(issues)


@dataclass(frozen=True, slots=True)
class _Bound:
    offer: _Offer
    low: Fraction
    high: Fraction

    def amount_for(self, remaining: Fraction) -> Fraction:
        amount = remaining / self.offer.ratio
        if self.offer.step is not None:
            amount = ceil(amount / self.offer.step) * self.offer.step
        return min(self.high, max(self.low, amount))

    def decrement(self, amount: Fraction) -> Fraction:
        if self.offer.step is None or amount <= self.low:
            return amount
        return self.offer.step


def _splits(
    need: Need,
    bounds: tuple[_Bound, ...],
    demand: Fraction,
    search: Search,
) -> Iterator[tuple[Part, ...]]:
    # Put flexible amounts last so one flexible offer can absorb the exact remainder.
    bounds = tuple(sorted(bounds, key=lambda bound: bound.offer.step is None))
    capacity = [Fraction(0)] * (len(bounds) + 1)
    for index in range(len(bounds) - 1, -1, -1):
        bound = bounds[index]
        capacity[index] = capacity[index + 1] + bound.high * bound.offer.ratio
    if capacity[0] < demand:
        return

    def amounts(index: int, remaining: Fraction) -> Iterator[Fraction]:
        yield Fraction(0)
        bound = bounds[index]
        offer = bound.offer
        amount = bound.amount_for(remaining)
        if offer.step is None and index < len(bounds) - 1:
            # For multiple indefinitely divisible offers, sample the interval.
            # Its boundaries need not contain tariff thresholds or the optimum.
            lower = max(bound.low, (remaining - capacity[index + 1]) / offer.ratio)
            yield amount
            if lower < amount:
                search.sampled = True
                if lower > 0:
                    yield lower
                yield (amount + lower) / 2
        elif index == len(bounds) - 1:
            yield amount
        else:
            minimum = max(bound.low, (remaining - capacity[index + 1]) / offer.ratio)
            count = floor((amount - minimum) / offer.step) + 1
            yield from (amount - offset * offer.step for offset in range(max(0, count)))

    by_offer = {bound.offer.candidate.offer_id: bound for bound in bounds}
    # Keep catalog size independent of the Python recursion limit.
    pending = [(0, demand, (), amounts(0, demand))]
    while pending:
        index, remaining, parts, choices = pending[-1]
        quantity = next(choices, None)
        if quantity is None:
            pending.pop()
            continue
        if not search.visit():
            return
        if quantity > 0:
            part = Part(need, bounds[index].offer, quantity)
            remaining -= part.covered
            parts = (*parts, part)
        if remaining <= 0:
            # Drop superfluous allocations or increments.
            if len(parts) > 1 and all(
                by_offer[part.offer.candidate.offer_id].decrement(part.amount) * part.offer.ratio > -remaining
                for part in parts
            ):
                yield parts
        elif index + 1 < len(bounds) and capacity[index + 1] >= remaining:
            pending.append((index + 1, remaining, parts, amounts(index + 1, remaining)))


def plans(
    need: Need, options: tuple[_Offer, ...], used: Mapping[UUID, Fraction], search: Search,
) -> Iterator[tuple[Part, ...]]:
    demand = Fraction(need.quantity.value)
    groups = defaultdict(list)
    for offer in options:
        low, high = offer.bounds(demand, used.get(offer.candidate.offer_id, Fraction(0)))
        if high > 0 and high >= low:
            groups[_package_key(need, offer)].append(_Bound(offer, low, high))

    found = False
    fallback: tuple[Part, ...] = ()
    fallback_amount = Fraction(0)
    # Try direct offers first, so small search budgets can still produce a quote.
    for bounds in groups.values():
        for bound in bounds:
            if not search.visit():
                return
            amount = bound.amount_for(demand)
            part = Part(need, bound.offer, amount)
            if part.covered >= demand:
                found = True
                yield (part,)
        parts = tuple(Part(need, bound.offer, bound.high) for bound in bounds)
        covered = sum(part.covered for part in parts)
        if fallback_amount < covered < demand:
            fallback, fallback_amount = parts, covered
    for bounds in groups.values():
        if len(bounds) > 1:
            for parts in _splits(need, tuple(bounds), demand, search):
                found = True
                yield parts
            if search.truncated:
                return
    if not found and search.visit():
        yield fallback
