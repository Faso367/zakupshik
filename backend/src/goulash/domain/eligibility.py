"""Evaluate order size and delivery for a single offer."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from goulash.domain.offers import Quantity, at_most


class Eligibility(StrEnum):
    MATCH = "match"
    CLARIFY = "clarify"
    EXCLUDED = "excluded"


class Clarification(StrEnum):
    DELIVERY_UNKNOWN = "delivery_unknown"
    DELIVERY_PARTIAL = "delivery_partial"
    DELIVERY_MANUAL = "delivery_manual"
    MINIMUM_UNKNOWN = "minimum_unknown"
    MINIMUM_INCOMPARABLE = "minimum_incomparable"


@dataclass(frozen=True)
class Territory:
    code: str
    ancestors: tuple[str, ...] = ()

    def contains(self, other: "Territory") -> bool:
        return self.code == other.code or self.code in other.ancestors


@dataclass(frozen=True)
class DeliveryZone:
    included: Territory | None
    excluded: tuple[Territory, ...] = ()
    has_address_exclusions: bool = False
    source_confirmed: bool = False
    manual: bool = False


@dataclass(frozen=True)
class Condition:
    status: Eligibility
    reason: Clarification | None = None


def assess_zone(zone: DeliveryZone, target: Territory | None) -> Condition:
    if target is not None and any(exclusion.contains(target) for exclusion in zone.excluded):
        return Condition(Eligibility.EXCLUDED)
    if zone.included is None:
        return Condition(Eligibility.CLARIFY, Clarification.DELIVERY_UNKNOWN)
    if target is not None:
        covers_target = zone.included.contains(target)
        if not covers_target and not target.contains(zone.included):
            return Condition(Eligibility.EXCLUDED)
        if not zone.source_confirmed:
            reason = Clarification.DELIVERY_MANUAL if zone.manual else Clarification.DELIVERY_UNKNOWN
            return Condition(Eligibility.CLARIFY, reason)
        if (
            not covers_target
            or zone.has_address_exclusions
            or any(target.contains(exclusion) for exclusion in zone.excluded)
        ):
            return Condition(Eligibility.CLARIFY, Clarification.DELIVERY_PARTIAL)
    if not zone.source_confirmed:
        reason = Clarification.DELIVERY_MANUAL if zone.manual else Clarification.DELIVERY_UNKNOWN
        return Condition(Eligibility.CLARIFY, reason)
    return Condition(Eligibility.MATCH)


def assess_minimum(
    minimum: Quantity | None,
    order: Quantity | None,
    bag_weight_kg: Decimal | None = None,
) -> Condition | None:
    if order is None:
        return None
    if minimum is None:
        return Condition(Eligibility.CLARIFY, Clarification.MINIMUM_UNKNOWN)
    fits = at_most(minimum, order, bag_weight_kg)
    if fits is None:
        return Condition(Eligibility.CLARIFY, Clarification.MINIMUM_INCOMPARABLE)
    return Condition(Eligibility.MATCH if fits else Eligibility.EXCLUDED)


@dataclass(frozen=True)
class Assessment:
    delivery: Condition | None
    minimum: Condition | None

    @property
    def status(self) -> Eligibility:
        status = {condition.status for condition in (self.delivery, self.minimum) if condition}
        if Eligibility.EXCLUDED in status:
            return Eligibility.EXCLUDED
        if Eligibility.CLARIFY in status:
            return Eligibility.CLARIFY
        return Eligibility.MATCH

    @property
    def confirmed_conditions(self) -> int:
        return sum(
            condition is not None and condition.status == Eligibility.MATCH
            for condition in (self.delivery, self.minimum)
        )

    @property
    def reasons(self) -> tuple[Clarification, ...]:
        return tuple(
            condition.reason
            for condition in (self.delivery, self.minimum)
            if condition is not None and condition.reason is not None
        )
