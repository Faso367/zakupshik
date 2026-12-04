"""Reproduce the audited ProductCenter batch and optionally add it to goulash_stage."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from unicodedata import normalize

import sqlalchemy as sa

from goulash.application.import_catalog import Page, Snapshot, SourceError, prepare_import, persist_import
from goulash.bootstrap import Settings, create_db_engine, create_session_factory
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.source_store import SourceStore, lock_source_imports
from goulash.infrastructure.sources.productcenter import SPEC, ProductCenter


class Capture:
    def __init__(self, path: Path):
        self.path = path
        self.rows = {}
        self.urls = {}
        for line in (path / "manifest.jsonl").read_text().splitlines():
            row = json.loads(line)
            self.rows[row["key"]] = row
            self.urls[row["url"]] = row

    def page(self, row: dict) -> Page:
        if row["status"] != 200:
            raise SourceError("http_status", "The captured response was unsuccessful", http_status=row["status"])
        observed_at = datetime.fromisoformat(row["retrieved_at"])
        if observed_at.utcoffset() is None:
            raise ValueError("The capture must retain a timezone-aware observation time")
        return Page(row["url"], (self.path / f'{row["key"]}.html').read_bytes(), observed_at)

    def fetch(self, url: str) -> Page:
        row = self.urls.get(url)
        if row is None:
            raise SourceError("missing_capture", "No supplied response for this ProductCenter URL")
        return self.page(row)


def collect(cache: Path) -> tuple[dict, list[tuple[Snapshot, str]]]:
    capture = Capture(cache)
    adapter = ProductCenter()
    listing_keys = sorted(key for key in capture.rows if key.startswith("list-"))
    seen = {}
    counts = {}
    for key in listing_keys:
        listing = capture.page(capture.rows[key])
        links = tuple(adapter.profile_urls(listing))
        counts[listing.url] = len(links)
        for external_id, url in links:
            seen.setdefault(external_id, url)

    accepted = []
    rejected = []
    for external_id, url in seen.items():
        try:
            page = capture.fetch(url)
            snapshot = prepare_import(adapter.binding_for_profile(page), capture, adapter)
            if snapshot.binding.external_key.split(":")[1] != external_id:
                raise SourceError("identity_mismatch", "The captured profile differs from the listing card")
        except SourceError as exc:
            rejected.append({"url": url, "reason": exc.code})
        else:
            accepted.append((snapshot, hashlib.sha256(page.body).hexdigest()))
    return {
        "listings": counts,
        "distinct_listing_profiles": len(seen),
        "cached_profile_responses": sum(key.isdecimal() for key in capture.rows),
        "eligible_profiles": len(accepted),
        "rejected": rejected,
    }, accepted


def _name(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", normalize("NFKC", value).casefold().replace("ё", "е")))


def _identity_keys(snapshot: Snapshot) -> set[tuple[str, str]]:
    return {(identifier.kind, identifier.value) for identifier in snapshot.identifiers}


def _hints(snapshot: Snapshot) -> set[tuple[str, str]]:
    names = {("name", _name(value)) for value in (snapshot.company_name, snapshot.legal_name) if value}
    return names | {
        ("email", item.value.casefold())
        for item in snapshot.contacts
        if item.kind == "email"
    }


def _control_rows(session) -> dict:
    companies = {
        row.id: tuple(row)
        for row in session.execute(sa.select(
            db.Company.id, db.Company.name, db.Company.legal_name,
            db.Company.origin, db.Company.publication_status, db.Company.verification_status,
        ))
    }
    buyers = session.scalar(sa.text("SELECT count(*) FROM buyers"))
    return {"companies": companies, "buyers": buyers}


def apply_batch(engine, batch: list[tuple[Snapshot, str]], *, expected_database: str) -> dict:
    sessions = create_session_factory(engine)
    with sessions.begin() as session:
        if session.scalar(sa.text("SELECT current_database()")) != expected_database:
            raise RuntimeError("The import reached a different database than the selected target")
        if expected_database == "goulash_stage" and session.scalar(sa.text("SELECT current_schema()")) != "public":
            raise RuntimeError("The stage import requires the public schema")
        lock_source_imports(session)
        before = _control_rows(session)
        known_identifiers = {
            (kind, value) for kind, value in session.execute(
                sa.select(db.CompanyIdentifier.kind, db.CompanyIdentifier.value)
            )
        }
        known_hints = {
            ("name", _name(value))
            for company in before["companies"].values()
            for value in company[1:3]
            if value
        }
        known_hints |= {
            ("email", email.casefold())
            for email in session.scalars(sa.select(db.Contact.value).where(db.Contact.kind == "email"))
        }
        known_urls = set(session.scalars(
            sa.select(db.SourceBinding.current_url).join(db.Source).where(db.Source.code == SPEC.code)
        ))
        inserted = []
        omitted = []
        batch_identifiers: set[tuple[str, str]] = set()
        batch_hints: set[tuple[str, str]] = set()
        store = SourceStore(session, SPEC)
        for snapshot, digest in batch:
            identifiers = _identity_keys(snapshot)
            hints = _hints(snapshot)
            if snapshot.page_url in known_urls:
                reason = "known_profile"
            elif identifiers & known_identifiers:
                reason = "existing_verified_identity"
            elif identifiers & batch_identifiers:
                reason = "duplicate_verified_identity"
            elif hints & (known_hints | batch_hints):
                reason = "possible_duplicate"
            else:
                persisted = persist_import(store, snapshot)
                if not all((persisted.company_created, persisted.offer_created, persisted.binding_created)):
                    raise RuntimeError("An existing row was selected for update during the additions-only import")
                batch_identifiers.update(identifiers)
                batch_hints.update(hints)
                product = next(item for item in snapshot.facts if item.kind == "product_identity")
                location = {item.kind: item.value for item in snapshot.company_facts}
                inserted.append({
                    "company_id": str(persisted.company_id),
                    "offer_id": str(persisted.offer_id),
                    "key": snapshot.binding.external_key,
                    "company": snapshot.company_name,
                    "product": product.value,
                    "evidence": product.excerpt,
                    "profile_url": snapshot.page_url,
                    "observed_at": snapshot.observed_at.isoformat(),
                    "response_sha256": digest,
                    "category": snapshot.category_name,
                    "region": location.get("company_region"),
                    "locality": location.get("company_locality"),
                    "legal_identifier_kinds": sorted({identifier.kind for identifier in snapshot.identifiers}),
                })
                continue
            omitted.append({"url": snapshot.page_url, "reason": reason})

        after = _control_rows(session)
        if (
            before["buyers"] != after["buyers"]
            or any(after["companies"].get(key) != row for key, row in before["companies"].items())
            or len(after["companies"]) - len(before["companies"]) != len(inserted)
        ):
            raise RuntimeError("An existing company or the buyer count changed during the additions-only import")
        return {
            "database": expected_database,
            "inserted": inserted,
            "omitted": omitted,
            "companies_before": len(before["companies"]),
            "companies_after": len(after["companies"]),
            "manual_companies_before": sum(row[3] == "manual" for row in before["companies"].values()),
            "buyers_before": before["buyers"],
            "categories_added": dict(Counter(row["category"] for row in inserted)),
            "regions_added": dict(Counter(row["region"] or "Не указано" for row in inserted)),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--apply-stage", action="store_true")
    args = parser.parse_args()
    evidence, batch = collect(args.cache)
    if args.apply_stage:
        database_url = Settings.from_env().database_url
        if database_url.database != "goulash_stage":
            parser.error("--apply-stage requires GOULASH_DATABASE_URL targeting goulash_stage")
        engine = create_db_engine(database_url)
        try:
            evidence.update(apply_batch(engine, batch, expected_database="goulash_stage"))
        finally:
            engine.dispose()
    args.evidence.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({
        "eligible": evidence["eligible_profiles"],
        "inserted": len(evidence.get("inserted", ())),
        "rejected": dict(Counter(row["reason"] for row in evidence["rejected"])),
        "omitted": dict(Counter(row["reason"] for row in evidence.get("omitted", ()))),
        "companies_before": evidence.get("companies_before"),
        "companies_after": evidence.get("companies_after"),
        "regions_added": evidence.get("regions_added"),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
