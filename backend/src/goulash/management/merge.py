"""Review and confirm supplier identities from the operator CLI."""

import argparse
import json
from dataclasses import asdict
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from goulash.application.merge import MergeConflict
from goulash.bootstrap import Settings, create_db_engine
from goulash.infrastructure.postgres.catalog_models import Company, Source
from goulash.infrastructure.postgres.jobs import PostgresRefreshJobs
from goulash.infrastructure.postgres.jobs_models import DedupReview
from goulash.infrastructure.postgres.merge import PostgresCompanyMerge, resolve_company_id
from goulash.infrastructure.postgres.source_store import lock_source_imports


def _list_pending(session: Session) -> list[dict]:
    reviews = session.execute(
        sa.select(DedupReview, Source.code)
        .join(Source, Source.id == DedupReview.source_id)
        .where(DedupReview.resolved_company_id.is_(None))
        .order_by(DedupReview.first_seen_at, DedupReview.source_id, DedupReview.external_key),
    )
    return [
        {
            "source_id": review.source_id, "source": code, "external_key": review.external_key,
            "reason": review.reason, "first_seen_at": review.first_seen_at, "last_seen_at": review.last_seen_at,
        }
        for review, code in reviews
    ]


def _confirm_source(session: Session, key: tuple[UUID, str], company_id: UUID) -> dict:
    lock_source_imports(session)
    company = session.get(Company, company_id, with_for_update=True)
    if company is None or company.publication_status != "published":
        raise MergeConflict("survivor_not_published")
    jobs = PostgresRefreshJobs(session)
    if jobs.active_for_company(company_id):
        raise MergeConflict("active_refresh")
    review = session.get(DedupReview, key)
    if review is None:
        raise MergeConflict("unknown_review")
    if review.resolved_company_id is not None:
        if resolve_company_id(session, review.resolved_company_id) != company_id:
            raise MergeConflict("review_already_resolved")
    else:
        review.resolved_company_id = company_id
        review.resolved_at = jobs.now()
    return {"company_id": company_id, "source_id": key[0], "external_key": key[1], "resolved_at": review.resolved_at}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list-pending")
    merge = commands.add_parser("merge", help="Confirm a merge or associate a reviewed source observation")
    merge.add_argument("--keep", type=UUID, required=True, help="Canonical company UUID")
    merge.add_argument("--duplicate", type=UUID, help="Company UUID to redirect")
    merge.add_argument("--source-id", type=UUID, help="Source UUID from list-pending")
    merge.add_argument("--external-key")
    args = parser.parse_args(argv)
    review = None
    if args.command == "merge":
        if (args.source_id is None) != (args.external_key is None):
            parser.error("--source-id and --external-key must be given together")
        if args.source_id is not None:
            review = (args.source_id, args.external_key)
        if args.duplicate is None and review is None:
            parser.error("Provide --duplicate or a pending source observation")

    engine = create_db_engine(Settings.from_env().database_url)
    try:
        try:
            with Session(engine) as session, session.begin():
                if args.command == "list-pending":
                    result = _list_pending(session)
                elif args.duplicate is None:
                    result = _confirm_source(session, review, args.keep)
                else:
                    result = asdict(PostgresCompanyMerge(session).merge(args.keep, args.duplicate, review_key=review))
        except MergeConflict as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps(result, default=str, ensure_ascii=False))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
