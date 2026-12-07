"""Translate purchase estimates and scoped supplier answers at the HTTP boundary."""

from datetime import date, datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from goulash.api.schemas.purchase_calculation import (
    ItemQuotePrice,
    PurchaseAllocation,
    PurchaseCalculation,
    PurchaseItemIssue,
    PurchaseItemQuoteInput,
    PurchaseMoney,
    PurchaseOfferLabels,
    PurchaseOfferQuoteInput,
    PurchaseQuoteInput,
    PurchaseShipment,
    PurchaseVariant,
    ShipmentQuoteTariff,
)
from goulash.application.catalog import OfferRow
from goulash.application.purchase import DraftErrors, Order as DraftOrder
from goulash.application.purchase_candidates import PurchaseCandidates, purchase_offer_fingerprints
from goulash.application.purchase_offer_confirmation import (
    OfferConfirmation,
    OfferConfirmationTarget,
    apply_offer_confirmations,
    offer_confirmation_target,
)
from goulash.domain.eligibility import Eligibility
from goulash.domain.offers import PriceKind
from goulash.domain.purchase import calculate
from goulash.domain.purchase_cost import convert
from goulash.domain.purchase_types import (
    PACKAGE_UNITS,
    Basis,
    Destination,
    ItemQuote,
    ItemTarget,
    Method,
    Need,
    Order,
    Package,
    Price,
    Quantity,
    Reason,
    ShipmentQuote,
    ShipmentTarget,
)
from goulash.infrastructure.postgres.purchase_models import PurchaseCalculationRow, PurchaseQuoteRow
from goulash.infrastructure.postgres.purchase_store import CalculationStale

FORMAT_VERSION = 1
PURCHASE_ZONE = ZoneInfo("Asia/Yekaterinburg")
_ITEM_QUOTE = TypeAdapter(ItemQuote)
_SHIPMENT_QUOTE = TypeAdapter(ShipmentQuote)
_ITEM_TARGET = TypeAdapter(ItemTarget)
_SHIPMENT_TARGET = TypeAdapter(ShipmentTarget)
_OFFER_TARGET = TypeAdapter(OfferConfirmationTarget)
_OFFER_CONFIRMATION = TypeAdapter(OfferConfirmation)
SavedQuote = ItemQuote | ShipmentQuote | OfferConfirmation


def domain_order(order: DraftOrder) -> Order:
    destination = Destination(order.destination.territory_code, order.destination.address)
    items = tuple(Need(item.id, item.category_id, Quantity(item.quantity, item.unit), item.product_id)
                  for item in order.items)
    return Order(order.id, destination, items, order.needed_by)


def read_quotes(rows: list[PurchaseQuoteRow], order: Order) -> dict[UUID, SavedQuote]:
    quotes = {}
    for row in rows:
        if row.needed_by != order.needed_by:
            continue
        stored = {**row.terms, "target": row.context}
        if row.kind == "item":
            quotes[row.target_id] = _ITEM_QUOTE.validate_python(stored)
        elif row.kind == "shipment":
            quotes[row.target_id] = _SHIPMENT_QUOTE.validate_python(stored)
        else:
            quotes[row.target_id] = _OFFER_CONFIRMATION.validate_python(stored)
    return quotes


def _money(amount: Decimal | None) -> PurchaseMoney | None:
    return PurchaseMoney(amount=amount) if amount is not None else None


def _labels(row: OfferRow) -> PurchaseOfferLabels:
    return PurchaseOfferLabels(supplier_name=row.supplier.name, product_name=row.product.name,
                               warehouse=row.offer.warehouse)


def make_snapshot(
    order: Order, revision: int, candidates: PurchaseCandidates, now: datetime,
    quotes: dict[UUID, SavedQuote], saved_target_ids: set[UUID],
) -> tuple[PurchaseCalculation, PurchaseCalculationRow]:
    enriched = apply_offer_confirmations(
        order, candidates.candidates_by_item,
        (quote for quote in quotes.values() if isinstance(quote, OfferConfirmation)),
    )
    result = calculate(
        order, enriched, calculated_on=now.astimezone(PURCHASE_ZONE).date(),
        item_quotes=tuple(quote for quote in quotes.values() if isinstance(quote, ItemQuote)),
        shipment_quotes=tuple(quote for quote in quotes.values() if isinstance(quote, ShipmentQuote)),
    )
    offers = candidates.offers_by_id
    contacts = candidates.contacts_by_supplier
    unresolved = {(issue.item_id, issue.offer_id) for issue in result.item_issues
                  if issue.reason == Reason.SALE_UNIT_UNKNOWN}
    confirmed = {(item_id, candidate.offer_id) for item_id, rows in enriched.items()
                 for candidate in rows if candidate.sale_unit is not None}
    offer_contexts = {}
    offer_ids = {}
    applied_offer_ids = set()
    for item in order.items:
        for candidate in candidates.candidates_by_item.get(item.id, ()):
            key = item.id, candidate.offer_id
            if candidate.sale_unit is not None or (key not in unresolved and key not in confirmed):
                continue
            target = offer_confirmation_target(order, item, candidate)
            target_id = uuid5(NAMESPACE_URL, f"goulash:purchase:offer:{order.id}:{item.id}:{candidate.offer_id}")
            offer_contexts[str(target_id)] = _OFFER_TARGET.dump_python(target, mode="json")
            offer_ids[key] = target_id
            quote = quotes.get(target_id)
            if key in confirmed and quote is not None and quote.target == target:
                applied_offer_ids.add(target_id)
    contexts = {}
    variants = []
    for variant in result.variants:
        allocations = []
        shipments = []
        targets = {"item": {}, "shipment": {}}
        for line in variant.allocations:
            target = line.target
            targets["item"][str(line.id)] = _ITEM_TARGET.dump_python(target, mode="json")
            quote = quotes.get(line.id)
            allocations.append(PurchaseAllocation(
                id=line.id, item_id=target.item_id, supplier_id=target.supplier_id, product_id=target.product_id,
                offer_id=target.offer_id, shipment_id=line.shipment_id, labels=_labels(offers[target.offer_id]),
                quantity=line.quantity.value, unit=line.quantity.unit, sales_quantity=target.quantity,
                packages=list(target.packages), unit_price=line.unit_price, line_total=_money(line.cost.amount),
                cost=line.cost, availability=line.availability, reasons=list(line.reasons),
                quote_saved=quote is not None and quote.target == target,
                offer_quote_target_id=offer_ids.get((target.item_id, target.offer_id)),
            ))
        for shipment in variant.shipments:
            target = shipment.target
            row = offers[target.allocations[0].offer_id]
            targets["shipment"][str(shipment.id)] = _SHIPMENT_TARGET.dump_python(target, mode="json")
            quote = quotes.get(shipment.id)
            shipments.append(PurchaseShipment(
                id=shipment.id, supplier_id=shipment.supplier_id, supplier_name=row.supplier.name,
                warehouse_id=shipment.warehouse_id, warehouse=row.offer.warehouse, method=shipment.method,
                coverage=shipment.coverage, contacts=list(contacts.get(shipment.supplier_id, ())),
                tariff=shipment.tariff, cost=shipment.cost, arrives_by=shipment.arrives_by,
                minimum_order=shipment.minimum_order, free_from=shipment.free_from,
                free_delivery_applied=shipment.free_delivery_applied, reasons=list(shipment.reasons),
                quote_saved=quote is not None and quote.target == target,
            ))
        contexts[str(variant.id)] = targets
        variants.append(PurchaseVariant(
            id=variant.id, status=variant.status, allocations=allocations, shipments=shipments,
            coverage=list(variant.coverage), known_total=_money(variant.known_total), total=_money(variant.total),
            lower_total=_money(variant.lower_total), upper_total=_money(variant.upper_total),
            surplus=list(variant.surplus), reasons=list(variant.reasons),
        ))

    issues = []
    for issue in result.item_issues:
        row = offers.get(issue.offer_id)
        offer_target_id = offer_ids.get((issue.item_id, issue.offer_id))
        issues.append(PurchaseItemIssue(
            item_id=issue.item_id, reason=issue.reason, limit=issue.limit, offer_id=issue.offer_id,
            supplier_id=row.supplier.id if row else None, product_id=row.product.id if row else None,
            labels=_labels(row) if row else None, contacts=list(contacts.get(row.supplier.id, ())) if row else [],
            quote_target_id=offer_target_id, quote_saved=offer_target_id in saved_target_ids,
        ))
    unmatched = set(result.unmatched_quote_targets)
    unmatched_ids = (saved_target_ids - quotes.keys()) | {
        target_id for target_id, quote in quotes.items()
        if quote.target in unmatched or (isinstance(quote, OfferConfirmation) and target_id not in applied_offer_ids)
    }
    view = PurchaseCalculation(
        id=uuid4(), order_id=order.id, revision=revision, calculated_at=now,
        search_complete=result.search_complete, states_visited=result.states_visited,
        best_variant_id=result.best_variant_id, variants=variants,
        uncovered_items=list(result.uncovered_items), item_issues=issues,
        unmatched_quote_target_ids=sorted(unmatched_ids),
    )
    snapshot = PurchaseCalculationRow(
        id=view.id, order_id=order.id, revision=revision, calculated_at=now, format_version=FORMAT_VERSION,
        payload={
            "view": view.model_dump(mode="json"), "variants": contexts, "offers": offer_contexts,
            "offer_fingerprints": purchase_offer_fingerprints(
                candidates, {line.offer_id for variant in variants for line in variant.allocations},
            ),
        },
    )
    return view, snapshot


def snapshot_view(snapshot: PurchaseCalculationRow) -> PurchaseCalculation:
    if snapshot.format_version != FORMAT_VERSION:
        raise CalculationStale
    return PurchaseCalculation.model_validate(snapshot.payload["view"])


def make_quote(
    snapshot: PurchaseCalculationRow, target_id: UUID, body: PurchaseQuoteInput, now: datetime,
) -> PurchaseQuoteRow:
    if snapshot.id != body.calculation_id or snapshot.format_version != FORMAT_VERSION:
        raise CalculationStale
    if isinstance(body, PurchaseOfferQuoteInput):
        context = snapshot.payload["offers"].get(str(target_id))
        variant_id = None
    else:
        variant_id = body.variant_id
        variant = snapshot.payload["variants"].get(str(variant_id))
        if variant is None:
            raise DraftErrors([("variant_id", "quote_variant_unknown")])
        context = variant[body.kind].get(str(target_id))
    if context is None:
        raise DraftErrors([("target_id", "quote_target_unknown")])
    if body.answered_on is not None and body.answered_on > now.astimezone(PURCHASE_ZONE).date():
        raise DraftErrors([("answered_on", "quote_answer_in_future")])

    if isinstance(body, PurchaseItemQuoteInput):
        target = _ITEM_TARGET.validate_python(context)
        price = None
        if body.price is not None:
            if convert(target.quantity, body.price.unit, target.packages) is None:
                raise DraftErrors([("price.unit", "quote_unit_incompatible")])
            price = _fixed_price(body.price, body.answered_on)
        payload = _ITEM_QUOTE.dump_python(ItemQuote(target, price, body.availability_confirmed is True), mode="json")
    elif not isinstance(body, PurchaseOfferQuoteInput):
        target = _SHIPMENT_TARGET.validate_python(context)
        tariff = _fixed_price(body.tariff, body.answered_on) if body.tariff is not None else None
        payload = _SHIPMENT_QUOTE.dump_python(ShipmentQuote(
            target, tariff, body.arrives_by, Eligibility.MATCH if body.coverage_confirmed else None,
            Method(body.method) if body.method is not None else None,
        ), mode="json")
    else:
        payload = _offer_terms(body, context)
    payload.pop("target")
    return PurchaseQuoteRow(
        order_id=snapshot.order_id, target_id=target_id, kind=body.kind, calculation_id=snapshot.id,
        variant_id=variant_id, answered_on=body.answered_on, recorded_at=now, context=context, terms=payload,
    )


def _offer_terms(body: PurchaseOfferQuoteInput, context: dict) -> dict:
    target = _OFFER_TARGET.validate_python(context)
    packages = []
    for index, package in enumerate(body.packages):
        try:
            packages.append(Package(package.unit, Quantity(Decimal(package.content.value), package.content.unit)))
        except ValueError:
            raise DraftErrors([(f"packages.{index}.content.value", "quote_package_incompatible")]) from None
    if len({package.unit for package in packages}) != len(packages):
        raise DraftErrors([("packages", "quote_package_duplicate")])
    known = {package.unit: package for package in target.catalog_packages}
    if any(package.unit in known and package != known[package.unit] for package in packages):
        raise DraftErrors([("packages", "quote_package_conflicts_with_catalog")])
    terms = {field: Decimal(value) for field in ("sale_step", "minimum", "stock")
             if (value := getattr(body, field)) is not None}
    if body.sale_unit in (PACKAGE_UNITS | {"piece"}):
        invalid = [(field, "quote_whole_quantity_required") for field, value in terms.items()
                   if value != value.to_integral_value()]
        if invalid:
            raise DraftErrors(invalid)
    confirmation = OfferConfirmation(target=target, sale_unit=body.sale_unit, packages=tuple(packages), **terms)
    return _OFFER_CONFIRMATION.dump_python(confirmation, mode="json")


def _fixed_price(terms: ItemQuotePrice | ShipmentQuoteTariff, answered_on: date | None) -> Price:
    return Price(
        kind=PriceKind.FIXED, amount=Decimal(terms.amount), currency=terms.currency, unit=terms.unit, vat=terms.vat,
        vat_rate=Decimal(terms.vat_rate) if terms.vat_rate is not None else None,
        basis=Basis.QUOTED, observed_on=answered_on,
    )
