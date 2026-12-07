"""Published catalog data used to prepare and calculate purchases."""

from collections import defaultdict
from collections.abc import Set
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from goulash.application.catalog import Contact, OfferRow
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_read import (
    PILOT_CATEGORY_SYNONYMS,
    PostgresCatalogReader,
    catalog_contact,
)
from goulash.infrastructure.postgres.catalog_store import normalize_category_name


_CATEGORY_SYNONYMS = {
    **PILOT_CATEGORY_SYNONYMS,
    "сахар-песок": "сахар",
}
_WORD_FORMS = {"яйца": "яйцо", "яиц": "яйцо"}


@dataclass(frozen=True)
class PurchaseItemSuggestion:
    kind: Literal["category", "product"]
    category_id: UUID
    product_id: UUID | None
    label: str
    category_name: str
    supplier_name: str | None


class PostgresPurchaseCatalog:
    def __init__(self, session: Session, *, offer_ids: Set[UUID] | None = None):
        self.session = session
        self.offer_ids = offer_ids

    def offers(
        self, *, category_id: UUID, supplier_product_id: UUID | None = None,
    ) -> tuple[OfferRow, ...]:
        """Return every published offer matching both IDs, with its own conditions."""
        return PostgresCatalogReader(self.session).offers(
            category_id=category_id, supplier_product_id=supplier_product_id, offer_ids=self.offer_ids,
        )

    def contacts_for_suppliers(self, supplier_ids: Set[UUID]) -> dict[UUID, tuple[Contact, ...]]:
        """Return the available phone and email records in a single batch."""
        if not supplier_ids:
            return {}
        records = self.session.scalars(
            select(db.Contact)
            .join(db.Contact.company)
            .where(
                db.Company.publication_status == "published",
                db.Contact.company_id.in_(supplier_ids),
                db.Contact.kind.in_(("email", "phone")),
            )
            .order_by(
                db.Contact.company_id, db.Contact.kind, db.Contact.value,
                db.Contact.observed_at.desc().nulls_last(), db.Contact.id,
            )
        )
        contacts: dict[UUID, dict[tuple[str, str], Contact]] = defaultdict(dict)
        for record in records:
            contact = catalog_contact(record)
            if contact is not None:
                # The same public contact can be reported by multiple bindings.
                contacts[record.company_id].setdefault((contact.kind, contact.value), contact)
        return {supplier_id: tuple(items.values()) for supplier_id, items in contacts.items()}

    def suggest_items(self, query: str, *, limit: int = 20) -> tuple[PurchaseItemSuggestion, ...]:
        """Search labels and category synonyms. A product appears once per category."""
        query = normalize_category_name(query)
        if not query or limit <= 0:
            return ()

        categories = self.session.execute(select(db.Category.id, db.Category.name))
        suggestions = [
            PurchaseItemSuggestion("category", category_id, None, name, name, supplier_name=None)
            for category_id, name in categories
        ]
        products = self.session.execute(
            select(db.Category.id, db.Category.name, db.SupplierProduct.id, db.SupplierProduct.name, db.Company.name)
            .select_from(db.Offer)
            .join(db.Offer.category)
            .join(db.Offer.supplier_product)
            .join(db.SupplierProduct.company)
            .where(db.Company.publication_status == "published", db.SupplierProduct.name.is_not(None))
            .distinct()
        )
        suggestions.extend(
            PurchaseItemSuggestion("product", category_id, product_id, name, category_name, supplier_name)
            for category_id, category_name, product_id, name, supplier_name in products if name and name.strip()
        )

        matches = []
        for item in suggestions:
            label = normalize_category_name(item.label)
            rank = _match_rank(label, query, category=item.kind == "category")
            if rank is None:
                continue
            sort_key = (rank, item.kind, label, item.category_name, item.category_id, item.product_id)
            matches.append((sort_key, item))
        matches.sort(key=lambda match: match[0])
        return tuple(item for _, item in matches[:limit])


def _match_rank(label: str, query: str, *, category: bool) -> int | None:
    if label == query:
        return 0
    if label.startswith(query):
        return 1
    query_words = set(query.split())
    label_words = set(label.split())
    if query in label or query_words <= label_words:
        return 2
    # "Яйца" and "яиц" also match exact products recorded as "яйцо".
    canonical_query = {_WORD_FORMS.get(word, word) for word in query_words}
    canonical_label = {_WORD_FORMS.get(word, word) for word in label_words}
    if canonical_query <= canonical_label:
        return 3
    if category and any(
        name == label and synonym.startswith(query) for synonym, name in _CATEGORY_SYNONYMS.items()
    ):
        return 3
    return None
