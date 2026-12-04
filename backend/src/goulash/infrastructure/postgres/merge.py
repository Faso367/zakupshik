"""Company redirects and a transaction that preserves public and personal references."""

from collections import defaultdict
from collections.abc import Iterable
from re import sub
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from goulash.application.merge import MergeConflict, MergedCompany
from goulash.application.import_catalog import Snapshot, VerifiedIdentifier
from goulash.infrastructure.postgres.catalog_models import (
    Company,
    CompanyIdentifier,
    Contact,
    Fact,
    SourceBinding,
    SupplierProduct,
)
from goulash.infrastructure.postgres.comments import moved_submission_key, public_comments
from goulash.infrastructure.postgres.catalog_store import normalize_category_name
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_models import DedupReview
from goulash.infrastructure.postgres.source_store import lock_source_imports


def resolve_company_id(session: Session, company_id: UUID) -> UUID | None:
    seen = set()
    while company_id not in seen:
        seen.add(company_id)
        row = session.execute(
            sa.select(Company.id, Company.merged_into_id).where(Company.id == company_id),
        ).one_or_none()
        if row is None or row.merged_into_id is None:
            return row.id if row else None
        company_id = row.merged_into_id
    raise MergeConflict("circular_redirect")


def record_review(session: Session, source_id: UUID, external_key: str, reason: str) -> None:
    statement = insert(DedupReview).values(source_id=source_id, external_key=external_key, reason=reason)
    session.execute(statement.on_conflict_do_update(
        index_elements=[DedupReview.source_id, DedupReview.external_key],
        set_={"reason": statement.excluded.reason, "last_seen_at": sa.func.clock_timestamp()},
        where=DedupReview.resolved_company_id.is_(None),
    ))


def _contact_key(kind: str, value: str) -> tuple[str, str] | None:
    if kind == "phone":
        digits = sub(r"[^0-9]", "", value)
        if len(digits) == 10:
            digits = "7" + digits
        if len(digits) == 11 and digits.startswith("8"):
            digits = "7" + digits[1:]
        return (kind, digits) if len(digits) >= 7 else None
    if kind in ("email", "website", "form"):
        return kind, value.strip().casefold().rstrip("/")
    return None


class DiscoveryMatches:
    """Names and contacts nominate candidates for review, never for a merge."""

    def __init__(self, session: Session):
        self.names = defaultdict(set)
        self.contacts = defaultdict(set)
        self.strong_owners = {}
        self.strong_values = defaultdict(lambda: defaultdict(set))
        for company_id, name in session.execute(
            sa.select(Company.id, Company.name).where(Company.publication_status == "published"),
        ):
            self.names[normalize_category_name(name)].add(company_id)
        for company_id, kind, value in session.execute(
            sa.select(Contact.company_id, Contact.kind, Contact.value)
            .join(Company, Company.id == Contact.company_id).where(Company.publication_status == "published"),
        ):
            key = _contact_key(kind, value)
            if key is not None:
                self.contacts[key].add(company_id)
        for identifier in session.scalars(sa.select(CompanyIdentifier)):
            self._remember_identifier(identifier.company_id, identifier.kind, identifier.value)

    def _remember_identifier(self, company_id: UUID, kind: str, value: str) -> None:
        kind = kind.removeprefix("ru_")
        self.strong_owners[kind, value] = company_id
        self.strong_values[company_id][kind].add(value)

    def remember(self, company_id: UUID, snapshot: Snapshot) -> None:
        self.names[normalize_category_name(snapshot.company_name)].add(company_id)
        for contact in snapshot.contacts:
            key = _contact_key(contact.kind, contact.value)
            if key is not None:
                self.contacts[key].add(company_id)
        for identifier in snapshot.identifiers:
            self._remember_identifier(company_id, identifier.kind, identifier.value)

    def _could_match(self, candidates: Iterable[UUID], identifiers: tuple[VerifiedIdentifier, ...]) -> bool:
        return any(
            not any(
                (values := self.strong_values[company_id].get(identifier.kind.removeprefix("ru_")))
                and identifier.value not in values
                for identifier in identifiers
            )
            for company_id in candidates
        )

    def reason(self, snapshot: Snapshot) -> str | None:
        if any((item.kind.removeprefix("ru_"), item.value) in self.strong_owners for item in snapshot.identifiers):
            return None  # The importer validates the identity and owns the exact match.
        close_contacts = set()
        for contact in snapshot.contacts:
            key = _contact_key(contact.kind, contact.value)
            if key is not None:
                close_contacts.update(self.contacts[key])
        if self._could_match(close_contacts, snapshot.identifiers):
            return "possible_duplicate_contact"
        candidates = self.names[normalize_category_name(snapshot.company_name)]
        if self._could_match(candidates, snapshot.identifiers):
            return "possible_duplicate"
        return None


class PostgresCompanyMerge:
    def __init__(self, session: Session):
        self.session = session

    def merge(
        self, company_id: UUID, duplicate_id: UUID, *, review_key: tuple[UUID, str] | None = None,
    ) -> MergedCompany:
        if company_id == duplicate_id:
            raise MergeConflict("identical_company_ids")
        lock_source_imports(self.session)
        review = self.session.get(DedupReview, review_key) if review_key is not None else None
        if review_key is not None and review is None:
            raise MergeConflict("unknown_review")
        if review is not None and review.resolved_company_id is not None:
            if resolve_company_id(self.session, review.resolved_company_id) != company_id:
                raise MergeConflict("review_already_resolved")
        companies = {
            company.id: company for company in self.session.scalars(
                sa.select(Company).where(Company.id.in_((company_id, duplicate_id)))
                .order_by(Company.id).with_for_update(),
            )
        }
        survivor, duplicate = companies.get(company_id), companies.get(duplicate_id)
        if survivor is None or duplicate is None:
            raise MergeConflict("unknown_company")
        if survivor.merged_into_id is not None:
            raise MergeConflict("survivor_already_merged")
        if duplicate.merged_into_id is not None:
            if resolve_company_id(self.session, duplicate_id) == company_id:
                self._resolve_review(review, company_id)
                return MergedCompany(company_id, duplicate_id, 0)
            raise MergeConflict("duplicate_already_merged")

        jobs = PostgresRefreshJobs(self.session)
        if jobs.active_for_company(company_id) or jobs.active_for_company(duplicate_id):
            raise MergeConflict("active_refresh")
        if survivor.publication_status != "published":
            raise MergeConflict("survivor_not_published")
        self._check_identifiers(company_id, duplicate_id)

        self._merge_company_facts(company_id, duplicate_id)
        self._move_comments(company_id, duplicate_id)
        moved_products = self.session.execute(
            sa.update(SupplierProduct).where(SupplierProduct.company_id == duplicate_id)
            .values(company_id=company_id),
        ).rowcount
        for model in (Contact, SourceBinding, CompanyIdentifier):
            self.session.execute(
                sa.update(model).where(model.company_id == duplicate_id).values(company_id=company_id),
            )

        # Product, offer, candidate and selection UUIDs continue to resolve through these rows.
        duplicate.publication_status = "merged"
        duplicate.merged_into_id = company_id
        survivor.legal_name = survivor.legal_name or duplicate.legal_name
        if duplicate.verification_status == "verified":
            survivor.verification_status = "verified"
        self._resolve_review(review, company_id)
        self.session.flush()
        return MergedCompany(company_id, duplicate_id, moved_products)

    def _merge_company_facts(self, company_id: UUID, duplicate_id: UUID) -> None:
        facts = self.session.scalars(
            sa.select(Fact).where(
                Fact.company_id.in_((company_id, duplicate_id)),
                Fact.status.in_(("current", "disputed")),
            ).with_for_update(),
        ).all()
        current = {(fact.kind, fact.scope_key): fact for fact in facts if fact.company_id == company_id}
        for fact in facts:
            if fact.company_id != duplicate_id:
                continue
            existing = current.get((fact.kind, fact.scope_key))
            if existing is not None:
                if existing.value != fact.value or fact.status == "disputed":
                    existing.status = "disputed"
                fact.status = "superseded"
        self.session.flush()
        self.session.execute(sa.update(Fact).where(Fact.company_id == duplicate_id).values(company_id=company_id))

    def _check_identifiers(self, company_id: UUID, duplicate_id: UUID) -> None:
        identifiers = self.session.scalars(sa.select(CompanyIdentifier).where(
            CompanyIdentifier.company_id.in_((company_id, duplicate_id)),
        )).all()
        by_company: dict[UUID, dict[str, set[str]]] = {company_id: {}, duplicate_id: {}}
        for item in identifiers:
            kind = item.kind.removeprefix("ru_")
            by_company[item.company_id].setdefault(kind, set()).add(item.value)
        survivor, duplicate = by_company[company_id], by_company[duplicate_id]
        for kind in ("inn", "ogrn"):
            if kind in survivor and kind in duplicate and survivor[kind] != duplicate[kind]:
                raise MergeConflict(f"conflicting_{kind}")

    def _resolve_review(self, review: DedupReview | None, company_id: UUID) -> None:
        if review is not None and review.resolved_company_id is None:
            review.resolved_company_id = company_id
            review.resolved_at = PostgresRefreshJobs(self.session).now()

    def _move_comments(self, company_id: UUID, duplicate_id: UUID) -> None:
        notes = self.session.execute(sa.select(public_comments.c.id, public_comments.c.submission_key).where(
            public_comments.c.supplier_id == duplicate_id,
        )).all()
        if notes:
            self.session.execute(
                public_comments.update()
                .where(public_comments.c.id == sa.bindparam("comment_id"))
                .values(supplier_id=company_id, submission_key=sa.bindparam("new_key")),
                [
                    {"comment_id": note.id, "new_key": moved_submission_key(duplicate_id, note.submission_key)}
                    for note in notes
                ],
            )
