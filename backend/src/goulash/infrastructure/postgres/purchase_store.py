"""Transaction boundaries and catalog reference checks for purchase drafts."""

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from pydantic import TypeAdapter
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload, selectinload

from goulash.application.purchase import (
    CatalogSelection,
    Destination,
    Draft,
    ItemInput,
    Order,
    OrderItem,
    OrderNotFound,
    OrderStatus,
    OrderSummary,
    PurchaseUnit,
    RequestKeyConflict,
    RevisionConflict,
    StatusConflict,
    UnitDimension,
    draft_fingerprint,
    validate_draft,
)
from goulash.infrastructure.postgres.catalog_models import Category, Company, Offer, SupplierProduct, Territory
from goulash.infrastructure.postgres.catalog_store import normalize_category_name
from goulash.infrastructure.postgres.purchase_models import (
    PurchaseCalculationRow,
    PurchaseConfirmationRow,
    PurchaseDealRow,
    PurchaseItemRow,
    PurchaseOrderRow,
    PurchaseQuoteRow,
    PurchaseRequestRow,
    PurchaseUnitRow,
)

_ORDER_ADAPTER = TypeAdapter(Order)


class CalculationStale(Exception):
    """The snapshot no longer represents this version of the order."""


class CalculationNotFound(Exception):
    """The buyer owns the order but has never calculated it."""


def _selection(item: ItemInput | PurchaseItemRow) -> CatalogSelection:
    return item.category_id, item.product_id


def _summary(row: PurchaseOrderRow, item_count: int) -> dict:
    return {
        "id": row.id, "status": OrderStatus(row.status), "revision": row.revision,
        "created_at": row.created_at, "updated_at": row.updated_at,
        "needed_by": row.needed_by, "item_count": item_count,
    }


def _view(order: PurchaseOrderRow, available: set[CatalogSelection]) -> Order:
    return Order(
        **_summary(order, len(order.items)),
        destination=Destination(order.territory_code, order.address),
        items=tuple(
            OrderItem(item.id, item.category_id, item.product_id, item.description,
                      item.quantity, item.unit, _selection(item) not in available)
            for item in order.items
        ),
    )


class PostgresPurchaseStore:
    def __init__(self, db: Session):
        self.db = db

    def list_units(self, query: str, limit: int) -> list[PurchaseUnit]:
        normalized = normalize_category_name(query)
        matches = []
        for row in self.db.scalars(sa.select(PurchaseUnitRow)):
            score = 0
            if normalized:
                terms = [normalize_category_name(term) for term in (row.code, row.label, *row.search_terms)]
                scores = [0 if term == normalized else 1 if term.startswith(normalized) else 2
                          for term in terms if normalized in term]
                if not scores:
                    continue
                score = min(scores)
            matches.append((score, row.display_order, row.code, row))
        return [
            PurchaseUnit(row.code, row.label, UnitDimension(row.dimension), row.decimal_places,
                         row.base_unit, row.scale_to_base)
            for _, _, _, row in sorted(matches)[:limit]
        ]

    def list_orders(
        self, buyer_id: UUID, status: OrderStatus | None, offset: int, limit: int,
    ) -> list[OrderSummary]:
        item_count = (sa.select(sa.func.count()).select_from(PurchaseItemRow)
                      .where(PurchaseItemRow.order_id == PurchaseOrderRow.id).scalar_subquery())
        statement = sa.select(PurchaseOrderRow, item_count).where(PurchaseOrderRow.buyer_id == buyer_id)
        if status is not None:
            statement = statement.where(PurchaseOrderRow.status == status)
        rows = self.db.execute(statement.order_by(
            PurchaseOrderRow.updated_at.desc(), PurchaseOrderRow.id.desc(),
        ).offset(offset).limit(limit))
        return [OrderSummary(**_summary(row, count)) for row, count in rows]

    def get(self, buyer_id: UUID, order_id: UUID) -> Order:
        row = self._owned_order(buyer_id, order_id)
        return _view(row, self._available_selections(_selection(item) for item in row.items))

    def create(self, buyer_id: UUID, request_key: str, draft: Draft) -> Order:
        order_id = uuid4()
        request, replay = self._claim_request(buyer_id, "create", request_key, draft_fingerprint(draft), order_id)
        if replay:
            return self.get(buyer_id, request.result_id)
        row = PurchaseOrderRow(id=order_id, buyer_id=buyer_id, items=[])
        return self._write(row, draft, revision=1)

    def update(self, buyer_id: UUID, order_id: UUID, revision: int, draft: Draft) -> Order:
        row = self._draft_at_revision(buyer_id, order_id, revision, lock=True)
        return self._write(row, draft, revision=revision + 1)

    def calculation_inputs(
        self, buyer_id: UUID, order_id: UUID, revision: int,
    ) -> tuple[Order, UUID | None, list[PurchaseQuoteRow]]:
        row = self._draft_at_revision(buyer_id, order_id, revision)
        previous = self.db.scalar(
            sa.select(PurchaseCalculationRow.id).where(PurchaseCalculationRow.order_id == order_id),
        )
        quotes = list(self.db.scalars(
            sa.select(PurchaseQuoteRow).where(PurchaseQuoteRow.order_id == order_id).order_by(PurchaseQuoteRow.target_id),
        ))
        return _view(row, self._available_selections(_selection(item) for item in row.items)), previous, quotes

    def get_calculation(
        self, buyer_id: UUID, order_id: UUID, *, expected_revision: int | None = None,
    ) -> PurchaseCalculationRow:
        # A single statement reads the owned order and its current snapshot consistently.
        pair = self.db.execute(
            sa.select(PurchaseOrderRow.revision, PurchaseCalculationRow)
            .outerjoin(PurchaseCalculationRow, PurchaseCalculationRow.order_id == PurchaseOrderRow.id)
            .where(PurchaseOrderRow.buyer_id == buyer_id, PurchaseOrderRow.id == order_id),
        ).one_or_none()
        if pair is None:
            raise OrderNotFound
        revision, snapshot = pair
        if expected_revision is not None and revision != expected_revision:
            raise RevisionConflict
        if snapshot is None:
            raise CalculationNotFound
        if snapshot.revision != revision:
            raise CalculationStale
        return snapshot

    def save_calculation(
        self, buyer_id: UUID, snapshot: PurchaseCalculationRow, *, replaces: UUID | None,
    ) -> None:
        self._draft_at_revision(buyer_id, snapshot.order_id, snapshot.revision, lock=True)
        previous = self.db.get(PurchaseCalculationRow, snapshot.order_id)
        if (previous.id if previous else None) != replaces:
            raise CalculationStale
        self.db.merge(snapshot)
        self.db.commit()

    def save_quote(self, buyer_id: UUID, revision: int, quote: PurchaseQuoteRow) -> Order:
        row = self._draft_at_revision(buyer_id, quote.order_id, revision, lock=True)
        snapshot = self.db.get(PurchaseCalculationRow, row.id, populate_existing=True)
        if snapshot is None or snapshot.id != quote.calculation_id or snapshot.revision != revision:
            raise CalculationStale
        quote.author_id = buyer_id
        quote.needed_by = row.needed_by
        self.db.merge(quote)
        return self._commit_quote_change(row, quote.recorded_at)

    def delete_quote(self, buyer_id: UUID, order_id: UUID, revision: int, target_id: UUID, now: datetime) -> Order:
        row = self._draft_at_revision(buyer_id, order_id, revision, lock=True)
        quote = self.db.get(PurchaseQuoteRow, (order_id, target_id))
        if quote is None:
            raise OrderNotFound
        self.db.delete(quote)
        return self._commit_quote_change(row, now)

    def confirm(
        self, buyer_id: UUID, order_id: UUID, revision: int, request_key: str, fingerprint: bytes,
        calculation_id: UUID, now: datetime, freeze: Callable[[Order, PurchaseCalculationRow], dict],
    ) -> Order:
        row = self._owned_order(buyer_id, order_id, lock=True)
        request, replay = self._claim_request(buyer_id, "confirm", request_key, fingerprint, order_id)
        if replay:
            return _ORDER_ADAPTER.validate_python(request.response)
        self._check_revision_and_status(row, revision, OrderStatus.DRAFT)
        snapshot = self.db.get(PurchaseCalculationRow, order_id, populate_existing=True)
        if snapshot is None or snapshot.id != calculation_id or snapshot.revision != revision:
            raise CalculationStale
        order = self._current_view(row)
        variant = freeze(order, snapshot)
        self.db.add(PurchaseConfirmationRow(
            order_id=order_id, calculation_id=calculation_id, confirmed_at=now, variant=variant,
        ))
        row.status = OrderStatus.AWAITING_DELIVERY
        row.revision += 1
        row.updated_at = now
        confirmed = replace(order, status=OrderStatus.AWAITING_DELIVERY, revision=row.revision, updated_at=now)
        request.response = _ORDER_ADAPTER.dump_python(confirmed, mode="json")
        self.db.commit()
        return confirmed

    def get_confirmation(self, buyer_id: UUID, order_id: UUID) -> tuple[PurchaseConfirmationRow, UUID | None]:
        record = self.db.execute(
            sa.select(PurchaseConfirmationRow, PurchaseDealRow.id)
            .join(PurchaseOrderRow, PurchaseConfirmationRow.order_id == PurchaseOrderRow.id)
            .outerjoin(PurchaseDealRow, PurchaseDealRow.order_id == PurchaseConfirmationRow.order_id)
            .where(PurchaseOrderRow.id == order_id, PurchaseOrderRow.buyer_id == buyer_id),
        ).one_or_none()
        if record is None:
            raise OrderNotFound
        confirmation, deal_id = record
        return confirmation, deal_id

    def receive(
        self, buyer_id: UUID, order_id: UUID, revision: int, request_key: str, fingerprint: bytes,
        received_on: date, now: datetime, record: Callable[[UUID, PurchaseOrderRow, PurchaseConfirmationRow], dict],
    ) -> dict:
        row = self._owned_order(buyer_id, order_id, lock=True)
        deal_id = uuid4()
        request, replay = self._claim_request(buyer_id, "receive", request_key, fingerprint, deal_id)
        if replay:
            return self.get_deal(buyer_id, request.result_id).payload
        self._check_revision_and_status(row, revision, OrderStatus.AWAITING_DELIVERY)
        confirmation = self.db.get(PurchaseConfirmationRow, order_id)
        if confirmation is None:
            raise OrderNotFound
        payload = record(deal_id, row, confirmation)
        self.db.add(PurchaseDealRow(id=deal_id, order_id=order_id, received_on=received_on, payload=payload))
        row.status = OrderStatus.RECEIVED
        row.revision += 1
        row.updated_at = now
        self.db.commit()
        return payload

    def _owned_deals(self, buyer_id: UUID) -> sa.Select[tuple[PurchaseDealRow]]:
        return (sa.select(PurchaseDealRow)
                .join(PurchaseOrderRow, PurchaseDealRow.order_id == PurchaseOrderRow.id)
                .where(PurchaseOrderRow.buyer_id == buyer_id))

    def list_deals(self, buyer_id: UUID, offset: int, limit: int) -> list[PurchaseDealRow]:
        return list(self.db.scalars(self._owned_deals(buyer_id).order_by(
            PurchaseDealRow.received_on.desc(), PurchaseOrderRow.updated_at.desc(), PurchaseDealRow.id.desc(),
        ).offset(offset).limit(limit)))

    def get_deal(self, buyer_id: UUID, deal_id: UUID) -> PurchaseDealRow:
        deal = self.db.scalar(self._owned_deals(buyer_id).where(PurchaseDealRow.id == deal_id))
        if deal is None:
            raise OrderNotFound
        return deal

    def repeat(self, buyer_id: UUID, deal_id: UUID, request_key: str, fingerprint: bytes) -> Order:
        deal = self.get_deal(buyer_id, deal_id)
        order_id = uuid4()
        request, replay = self._claim_request(buyer_id, "repeat", request_key, fingerprint, order_id)
        if replay:
            return _ORDER_ADAPTER.validate_python(request.response)

        # A received order's demand is frozen. Preserve old selections even if
        # withdrawn; the repeated draft will mark these for reselection.
        original = self._owned_order(buyer_id, deal.order_id)
        row = PurchaseOrderRow(
            id=order_id, buyer_id=buyer_id, territory_code=original.territory_code, address=original.address,
            items=[PurchaseItemRow(
                position=item.position, category_id=item.category_id, product_id=item.product_id,
                description=item.description, quantity=item.quantity, unit=item.unit,
            ) for item in original.items],
        )
        self.db.add(row)
        self.db.flush()
        repeated = self._current_view(row)
        request.response = _ORDER_ADAPTER.dump_python(repeated, mode="json")
        self.db.commit()
        return repeated

    def _claim_request(
        self, buyer_id: UUID, action: str, key: str, fingerprint: bytes, result_id: UUID,
    ) -> tuple[PurchaseRequestRow, bool]:
        # Concurrent inserts wait until the winning key and its result commit together.
        request = self.db.scalar(
            insert(PurchaseRequestRow).values(
                buyer_id=buyer_id, action=action, request_key=key, fingerprint=fingerprint, result_id=result_id,
            ).on_conflict_do_nothing().returning(PurchaseRequestRow),
        )
        if request is not None:
            return request, False
        previous = self.db.get(PurchaseRequestRow, (buyer_id, action, key))
        if previous.fingerprint != fingerprint:
            raise RequestKeyConflict
        return previous, True

    def _current_view(self, row: PurchaseOrderRow) -> Order:
        return _view(row, self._available_selections(_selection(item) for item in row.items))

    def _commit_quote_change(self, row: PurchaseOrderRow, now: datetime) -> Order:
        row.revision += 1
        row.updated_at = now
        available = self._available_selections(_selection(item) for item in row.items)
        self.db.flush()
        view = _view(row, available)
        self.db.commit()
        return view

    def _draft_at_revision(
        self, buyer_id: UUID, order_id: UUID, revision: int, *, lock: bool = False,
    ) -> PurchaseOrderRow:
        row = self._owned_order(buyer_id, order_id, lock=lock)
        self._check_revision_and_status(row, revision, OrderStatus.DRAFT)
        return row

    @staticmethod
    def _check_revision_and_status(row: PurchaseOrderRow, revision: int, status: OrderStatus) -> None:
        if row.revision != revision:
            raise RevisionConflict
        if row.status != status:
            raise StatusConflict

    def _owned_order(self, buyer_id: UUID, order_id: UUID, *, lock: bool = False) -> PurchaseOrderRow:
        statement = sa.select(PurchaseOrderRow).where(
            PurchaseOrderRow.buyer_id == buyer_id, PurchaseOrderRow.id == order_id,
        )
        if lock:
            # Lock the parent first. All edits to the child rows follow this lock.
            statement = statement.with_for_update().options(selectinload(PurchaseOrderRow.items))
        else:
            # Read items and revision from the same statement snapshot.
            statement = statement.options(joinedload(PurchaseOrderRow.items))
        row = self.db.execute(statement).unique().scalar_one_or_none()
        if row is None:
            raise OrderNotFound
        return row

    def _available_selections(self, selections: Iterable[CatalogSelection]) -> set[CatalogSelection]:
        requested = set(selections)
        if not requested:
            return set()
        categories = self.db.scalars(sa.select(Category.id).where(Category.id.in_({c for c, _ in requested})))
        available: set[CatalogSelection] = {(category_id, None) for category_id in categories}
        product_ids = {product_id for _, product_id in requested if product_id is not None}
        if product_ids:
            matching_pairs = self.db.execute(
                sa.select(Offer.category_id, Offer.supplier_product_id).distinct()
                .join(SupplierProduct, SupplierProduct.id == Offer.supplier_product_id)
                .join(Company, Company.id == SupplierProduct.company_id)
                .where(Offer.supplier_product_id.in_(product_ids), Company.publication_status == "published",
                       Company.merged_into_id.is_(None)),
            )
            available.update((category, product) for category, product in matching_pairs
                             if (category, product) in requested)
        return available

    def _write(self, row: PurchaseOrderRow, draft: Draft, *, revision: int) -> Order:
        existing = {item.id: item for item in row.items}
        territory_code = draft.destination.territory_code
        available = self._available_selections(_selection(item) for item in draft.items)
        territory_exists = territory_code is None or self.db.scalar(
            sa.select(sa.exists().where(Territory.code == territory_code)),
        )
        unit_precision = dict(self.db.execute(
            sa.select(PurchaseUnitRow.code, PurchaseUnitRow.decimal_places)
            .where(PurchaseUnitRow.code.in_({item.unit for item in draft.items})),
        ).tuples().all())
        validate_draft(
            draft, territory_exists=territory_exists, available_selections=available,
            unit_precision=unit_precision, previous_selections={key: _selection(item) for key, item in existing.items()},
        )

        row.revision = revision
        row.territory_code = territory_code
        row.address = draft.destination.address
        row.needed_by = draft.needed_by
        items = []
        for position, item_input in enumerate(draft.items):
            item = existing[item_input.id] if item_input.id is not None else PurchaseItemRow()
            item.position = position
            item.category_id = item_input.category_id
            item.product_id = item_input.product_id
            item.description = item_input.description
            item.quantity = item_input.quantity
            item.unit = item_input.unit
            items.append(item)
        row.items = items
        self.db.add(row)
        self.db.flush()
        view = _view(row, available)
        self.db.commit()
        return view
