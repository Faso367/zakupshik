from collections.abc import Collection
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from goulash.domain.contact_status import ContactStatus
from goulash.infrastructure.postgres.catalog_models import SupplierProduct
from goulash.infrastructure.postgres.catalog_store import public_company_id

contact_status_rows = sa.Table(
    "buyer_contact_statuses",
    sa.MetaData(),
    sa.Column("buyer_id", sa.Uuid, primary_key=True),
    sa.Column("supplier_product_id", sa.Uuid, primary_key=True),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
)


def contact_statuses(
    db: Session, buyer_id: UUID, product_ids: Collection[UUID]
) -> dict[UUID, ContactStatus]:
    if not product_ids:
        return {}
    rows = db.execute(
        sa.select(contact_status_rows.c.supplier_product_id, contact_status_rows.c.status)
        .where(
            contact_status_rows.c.buyer_id == buyer_id,
            contact_status_rows.c.supplier_product_id.in_(product_ids),
        )
    )
    return {product_id: ContactStatus(status) for product_id, status in rows}


class PostgresNegotiationStore:
    def __init__(self, db: Session):
        self.db = db

    def save_contact_status(self, buyer_id: UUID, product_id: UUID, status: ContactStatus) -> bool:
        company_id = self.db.scalar(
            sa.select(SupplierProduct.company_id).where(SupplierProduct.id == product_id)
        )
        if company_id is None or public_company_id(self.db, company_id, lock=True) is None:
            return False
        statement = insert(contact_status_rows).values(
            buyer_id=buyer_id, supplier_product_id=product_id, status=status.value, updated_at=sa.func.now()
        )
        self.db.execute(
            statement.on_conflict_do_update(
                index_elements=[contact_status_rows.c.buyer_id, contact_status_rows.c.supplier_product_id],
                set_={"status": statement.excluded.status, "updated_at": statement.excluded.updated_at},
                where=contact_status_rows.c.status != statement.excluded.status,
            )
        )
        self.db.commit()
        return True
