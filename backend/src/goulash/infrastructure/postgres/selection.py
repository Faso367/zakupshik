from collections.abc import Collection
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from goulash.infrastructure.postgres.catalog_models import Offer, SupplierProduct
from goulash.infrastructure.postgres.catalog_store import public_company_id

_metadata = sa.MetaData()
selections = sa.Table(
    "buyer_selections",
    _metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("buyer_id", sa.Uuid, nullable=False, unique=True),
)
selection_items = sa.Table(
    "selection_items",
    _metadata,
    sa.Column("selection_id", sa.Uuid, primary_key=True),
    sa.Column("offer_id", sa.Uuid, primary_key=True),
)


def selected_offer_ids(
    db: Session, buyer_id: UUID, offer_ids: Collection[UUID] | None = None
) -> set[UUID]:
    if offer_ids is not None and not offer_ids:
        return set()
    statement = (
        sa.select(selection_items.c.offer_id)
        .join(selections, selections.c.id == selection_items.c.selection_id)
        .where(selections.c.buyer_id == buyer_id)
    )
    if offer_ids is not None:
        statement = statement.where(selection_items.c.offer_id.in_(offer_ids))
    return set(db.scalars(statement))


def stage_selection_item(db: Session, buyer_id: UUID, offer_id: UUID) -> None:
    db.execute(
        insert(selections).values(id=uuid4(), buyer_id=buyer_id)
        .on_conflict_do_nothing(index_elements=[selections.c.buyer_id])
    )
    selection_id = db.scalar(sa.select(selections.c.id).where(selections.c.buyer_id == buyer_id))
    db.execute(insert(selection_items).values(selection_id=selection_id, offer_id=offer_id).on_conflict_do_nothing())


class PostgresSelectionStore:
    def __init__(self, db: Session):
        self.db = db

    def offer_ids(self, buyer_id: UUID) -> set[UUID]:
        return selected_offer_ids(self.db, buyer_id)

    def add_offer(self, buyer_id: UUID, offer_id: UUID) -> bool:
        company_id = self.db.scalar(
            sa.select(SupplierProduct.company_id).join_from(Offer, Offer.supplier_product).where(Offer.id == offer_id)
        )
        if company_id is None or public_company_id(self.db, company_id, lock=True) is None:
            return False
        stage_selection_item(self.db, buyer_id, offer_id)
        self.db.commit()
        return True

    def remove_offer(self, buyer_id: UUID, offer_id: UUID) -> None:
        self.db.execute(
            selection_items.delete()
            .where(
                selection_items.c.selection_id == sa.select(selections.c.id)
                .where(selections.c.buyer_id == buyer_id).scalar_subquery(),
                selection_items.c.offer_id == offer_id,
            )
        )
        self.db.commit()
