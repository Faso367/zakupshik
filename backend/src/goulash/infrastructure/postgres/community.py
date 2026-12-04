from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from goulash.application import catalog
from goulash.application.community import (
    CandidateDraft,
    CandidateKeyConflict,
    CandidateResult,
    CategoryExists,
    CategoryNotFound,
    DeliveryTerritoryNotFound,
    ManualDelivery,
)
from goulash.application.session import Buyer
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_read import PostgresCatalogReader
from goulash.infrastructure.postgres.catalog_store import normalize_category_name
from goulash.infrastructure.postgres.selection import stage_selection_item
from goulash.infrastructure.postgres.session import metadata

candidate_payloads = sa.Table(
    "manual_candidate_payloads",
    metadata,
    sa.Column("candidate_id", sa.Uuid, sa.ForeignKey(db.ManualCandidate.__table__.c.id, ondelete="CASCADE"),
              primary_key=True),
    sa.Column("request_digest", sa.String(64), nullable=False),
)


class PostgresCommunityStore:
    def __init__(self, session: Session):
        self.session = session

    def save_category(self, name: str, buyer: Buyer) -> catalog.Category:
        category_id = self.session.scalar(
            insert(db.Category)
            .values(id=uuid4(), name=name, normalized_name=normalize_category_name(name), author_id=buyer.id)
            .on_conflict_do_nothing(index_elements=[db.Category.normalized_name])
            .returning(db.Category.id)
        )
        if category_id is None:
            raise CategoryExists
        self.session.commit()
        return catalog.Category(category_id, name, catalog.Author(buyer.id, buyer.display_name))

    def save_candidate(
        self, draft: CandidateDraft, buyer_id: UUID, key: str, request_digest: str
    ) -> CandidateResult:
        lock_key = f"manual-candidate:{buyer_id}:{key}"
        self.session.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(lock_key, 0))))
        existing = self.session.execute(
            sa.select(db.SupplierProduct.company_id, db.ManualCandidate.offer_id, candidate_payloads.c.request_digest)
            .join(db.Offer, db.Offer.supplier_product_id == db.SupplierProduct.id)
            .join(db.ManualCandidate, db.ManualCandidate.offer_id == db.Offer.id)
            .outerjoin(candidate_payloads, candidate_payloads.c.candidate_id == db.ManualCandidate.id)
            .where(db.ManualCandidate.author_id == buyer_id, db.ManualCandidate.request_key == key)
        ).one_or_none()
        if existing is not None:
            if existing.request_digest != request_digest:
                raise CandidateKeyConflict
            self.session.commit()
            return CandidateResult(existing.company_id, existing.offer_id, created=False)

        if self.session.get(db.Category, draft.category_id) is None:
            raise CategoryNotFound
        territory_ids = self._territories(draft.delivery)
        company = db.Company(id=uuid4(), name=draft.name, publication_status="published", origin="manual")
        product = db.SupplierProduct(id=uuid4(), company=company)
        offer = db.Offer(id=uuid4(), supplier_product=product, category_id=draft.category_id)
        self.session.add_all((company, product, offer))
        self.session.flush()
        candidate = db.ManualCandidate(
            id=uuid4(), offer_id=offer.id, author_id=buyer_id, request_key=key, submitted_url=draft.source_url,
        )
        self.session.add(candidate)
        self.session.flush()
        self.session.execute(candidate_payloads.insert().values(candidate_id=candidate.id, request_digest=request_digest))
        if draft.contact is not None:
            self.session.add(db.Contact(company=company, kind=draft.contact.kind, value=draft.contact.value))
        if draft.delivery is not None:
            self._stage_delivery(offer.id, draft.delivery, territory_ids)
        stage_selection_item(self.session, buyer_id, offer.id)
        result = CandidateResult(company.id, offer.id, created=True)
        self.session.commit()
        return result

    def candidate_offer(self, offer_id: UUID) -> catalog.OfferRow | None:
        # A merge may move this product between the catalog reader's queries.
        # FOR SHARE synchronizes that change with the response read.
        product_id = self.session.scalar(
            sa.select(db.SupplierProduct.id)
            .join(db.Offer, db.Offer.supplier_product_id == db.SupplierProduct.id)
            .where(db.Offer.id == offer_id)
            .with_for_update(read=True, of=db.SupplierProduct)
        )
        if product_id is None:
            return None
        self.session.expire_all()
        offers = PostgresCatalogReader(self.session).offers(offer_ids={offer_id})
        return next(iter(offers), None)

    def _territories(self, delivery: ManualDelivery | None) -> list[UUID]:
        if delivery is None or not delivery.territory_codes:
            return []
        rows = self.session.scalars(
            sa.select(db.Territory.id).where(db.Territory.code.in_(delivery.territory_codes))
        ).all()
        if len(rows) != len(delivery.territory_codes):
            raise DeliveryTerritoryNotFound
        return list(rows)

    def _stage_delivery(
        self, offer_id: UUID, delivery: ManualDelivery, territory_ids: list[UUID],
    ) -> None:
        facts = _manual_facts(delivery)
        if territory_ids or facts or delivery.method or delivery.dispatch_location:
            for territory_id in territory_ids or [None]:
                rule = db.DeliveryRule(
                    id=uuid4(), offer_id=offer_id, territory_id=territory_id,
                    method="carrier" if delivery.method == "carrier" else "supplier_delivery",
                    dispatch_location=delivery.dispatch_location,
                )
                self.session.add(rule)
                self.session.flush()
                self.session.add_all(
                    db.Fact(
                        offer_id=offer_id, delivery_rule_id=rule.id, origin="manual",
                        kind=kind, value=value, original_text=original_text,
                    )
                    for kind, value, original_text in [
                        ("delivery_coverage", territory_id is not None, None), *facts,
                    ]
                )
        if delivery.pickup_available is True or delivery.pickup_info is not None:
            pickup = db.DeliveryRule(id=uuid4(), offer_id=offer_id, method="pickup")
            self.session.add(pickup)
            self.session.flush()
            self.session.add(
                db.Fact(
                    offer_id=offer_id, delivery_rule_id=pickup.id, kind="delivery_coverage",
                    origin="manual", value=True,
                )
            )
            if delivery.pickup_info is not None:
                self.session.add(
                    db.Fact(
                        offer_id=offer_id, delivery_rule_id=pickup.id, kind="pickup_address",
                        origin="manual", value=delivery.pickup_info, original_text=delivery.pickup_info,
                    )
                )
        elif delivery.pickup_available is False:
            self.session.add(db.Fact(offer_id=offer_id, kind="pickup_available", value=False, origin="manual"))


def _manual_facts(delivery: ManualDelivery) -> list[tuple[str, dict, str | None]]:
    facts = []
    if delivery.tariff_text is not None:
        facts.append((
            "delivery_tariff", {"kind": "unknown", "text": delivery.tariff_text}, delivery.tariff_text,
        ))
    if (lead := delivery.lead_time) is not None:
        value = {
            "minimum": lead.min, "maximum": lead.max, "unit": lead.unit,
            "starts_at": lead.start, "ends_at": lead.end, "text": lead.text,
        }
        facts.append(("delivery_lead_time", value, lead.text))
    if delivery.schedule is not None:
        facts.append(("delivery_schedule", {"text": delivery.schedule}, delivery.schedule))
    if (threshold := delivery.free_delivery_from) is not None:
        facts.append((
            "free_delivery_threshold",
            {"value": str(threshold.value), "unit": threshold.unit, "caveat": threshold.qualification},
            threshold.qualification,
        ))
    return facts
