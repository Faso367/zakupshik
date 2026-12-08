"""Load the verified batch into the local catalog preview in one transaction."""

import argparse
import hashlib
import json
import re
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from goulash.application.import_catalog import (
    Binding, DeliveryObservation, Observation, ObservedContact, Snapshot, SourceSpec,
    VerifiedIdentifier, persist_import,
)
from goulash.bootstrap import create_db_engine
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_store import CatalogStore
from goulash.infrastructure.postgres.merge import DiscoveryMatches
from goulash.infrastructure.postgres.source_store import SourceStore, lock_source_imports

DATABASE = "goulash_catalog_preview"
SOCKET = "/Volumes/ParallelsSSD/goulash-runtime/sockets/legacy"
SOURCE = "catalog-expansion-2026-12-08"
PACKS = {
    "initial": (SOURCE, "evidence.json"),
    "local": (f"{SOURCE}-local", "evidence-local.json"),
}


def fail(message):
    raise SystemExit(message)


def name_key(name):
    tokens = re.findall(r"[a-zа-я0-9]+", name.casefold().replace("ё", "е"))
    return " ".join(token for token in tokens if token not in {"ооо", "ао", "ип", "пк", "тд"})


def pack_snapshots(record, source, version):
    primary = record["key"]
    for index, page in enumerate(record["pages"]):
        if index and not any(page.get(field) for field in ("facts", "company_facts", "identifiers", "contacts", "delivery")):
            continue
        key = f"{primary}:{index}" if index else primary
        url = page["url"]
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            fail(f"Expected a public HTTPS source URL: {key}")
        yield Snapshot(
            binding=Binding(source, key, url),
            page_url=url,
            observed_at=datetime.fromisoformat(page["observed_at"]),
            adapter_version=version,
            company_name=record["company"],
            legal_name=record.get("legal_name"),
            product_name=record["product"],
            category_name=record["category"],
            facts=tuple(Observation(**fact) for fact in page.get("facts", ())),
            company_facts=tuple(Observation(**fact) for fact in page.get("company_facts", ())),
            identifiers=tuple(VerifiedIdentifier(**item) for item in page.get("identifiers", ())),
            contacts=tuple(ObservedContact(**contact) for contact in page.get("contacts", ())),
            delivery=tuple(
                DeliveryObservation(**{**rule, "facts": tuple(Observation(**item) for item in rule["facts"])})
                for rule in page.get("delivery", ())
            ),
            offer_binding_key=primary if index else None,
        )


def totals(session):
    return {
        label: session.scalar(select(func.count()).select_from(model))
        for label, model in (
            ("companies", db.Company), ("offers", db.Offer), ("sources", db.Source),
            ("bindings", db.SourceBinding), ("facts", db.Fact), ("evidence", db.FactEvidence),
        )
    }


def check_database(session):
    fingerprint = session.execute(text(
        "SELECT current_database(), inet_server_addr() IS NULL, version_num "
        "FROM public.alembic_version"
    )).one()
    if tuple(fingerprint) != (DATABASE, True, "0008"):
        fail("Expected the local preview database at revision 0008")


def check_categories(session, batch):
    categories = {
        row.name: row.id for row in session.scalars(select(db.Category))
    }
    for record, _ in batch:
        if categories.get(record["category"]) != UUID(record["category_id"]):
            fail(f"Unexpected category mapping for {record['category']}")


def check_new_companies(session, batch):
    seen_names = {
        name_key(name)
        for company in session.scalars(select(db.Company))
        for name in (company.name, company.legal_name)
        if name
    }
    known_urls = {
        url.rstrip("/")
        for binding in session.scalars(select(db.SourceBinding))
        for url in (binding.current_url, *binding.previous_urls)
    }
    known_sites = {
        urlsplit(url).hostname.removeprefix("www.")
        for url in session.scalars(select(db.Contact.value).where(db.Contact.kind == "website"))
        if urlsplit(url).hostname
    }
    matches = DiscoveryMatches(session)
    seen_identifiers = set()
    for record, snapshots in batch:
        if record.get("existing_offer_key"):
            continue
        primary = snapshots[0]
        names = {name_key(name) for name in (primary.company_name, primary.legal_name) if name}
        identifiers = tuple(item for snap in snapshots for item in snap.identifiers)
        keys = {(item.kind, item.value) for item in identifiers}
        contacts = tuple(contact for snap in snapshots for contact in snap.contacts)
        sites = {
            urlsplit(contact.value).hostname.removeprefix("www.")
            for contact in contacts if contact.kind == "website"
        }
        candidate = replace(primary, identifiers=identifiers, contacts=contacts)
        if (
            names & seen_names or sites & known_sites or keys & seen_identifiers
            or any(snap.page_url.rstrip("/") in known_urls for snap in snapshots)
            or any(key in matches.strong_owners for key in keys)
            or matches.reason(candidate)
        ):
            fail(f"Possible duplicate: {record['key']}. Nothing was written.")
        seen_names.update(names)
        known_sites.update(sites)
        seen_identifiers.update(keys)


def initial_offer(session, key):
    source_id = session.scalar(select(db.Source.id).where(db.Source.code == SOURCE))
    binding_key = session.get(db.SourceBindingKey, (source_id, key)) if source_id else None
    binding = session.get(db.SourceBinding, binding_key.binding_id) if binding_key else None
    if binding is None or binding.offer_id is None:
        fail(f"Load the initial batch first: {key}")
    return binding, session.get(db.Offer, binding.offer_id)


def geography(session, pack, already_loaded):
    for spec in pack.get("territories", []):
        parents = select(db.Territory.id).where(db.Territory.code == spec["parent_code"])
        parent_id = session.scalars(parents).one()
        territory = session.scalar(select(db.Territory).where(db.Territory.code == spec["code"]))
        expected = (spec["name"], spec["kind"], parent_id)
        if territory is None and not already_loaded:
            session.add(db.Territory(code=spec["code"], name=spec["name"], kind=spec["kind"], parent_id=parent_id))
        elif territory is None or (territory.name, territory.kind, territory.parent_id) != expected:
            fail(f"Unexpected territory: {spec['code']}")
    session.flush()
    for correction in pack.get("territory_corrections", []):
        binding, offer = initial_offer(session, correction["initial_key"])
        route = session.scalars(
            select(db.DeliveryRule)
            .join(db.Fact, db.Fact.delivery_rule_id == db.DeliveryRule.id)
            .join(db.FactEvidence)
            .where(
                db.DeliveryRule.offer_id == offer.id, db.DeliveryRule.method == "supplier_delivery",
                db.Fact.kind == "delivery_coverage", db.Fact.status == "current",
                db.FactEvidence.source_binding_id == binding.id,
                db.FactEvidence.excerpt == correction["excerpt"],
            )
        ).one()
        target = session.scalars(
            select(db.Territory.id).where(db.Territory.code == correction["territory_code"])
        ).one()
        if route.territory_id is None and not already_loaded:
            route.territory_id = target
        elif route.territory_id != target:
            fail(f"Unexpected stored delivery area: {correction['initial_key']}")
    session.flush()


def persist_record(session, store, record, snapshots):
    existing_offer_key = record.get("existing_offer_key")
    if existing_offer_key:
        _, offer = initial_offer(session, existing_offer_key)
        product = offer.supplier_product
        company = product.company
        if (
            len(snapshots) != 1
            or offer.category_id != UUID(record["category_id"])
            or (company.name, company.legal_name, product.name) != (
                record["company"], record.get("legal_name"), record["product"],
            )
            or company.publication_status != "published"
        ):
            fail(f"Unexpected target for supplemental evidence: {record['key']}")
        source_id = session.scalars(select(db.Source.id).where(db.Source.code == store.spec.code)).one()
        snapshot = snapshots[0]
        binding = CatalogStore(session).create_binding(
            db.SourceBinding(source_id=source_id, offer_id=offer.id, current_url=snapshot.page_url, previous_urls=[]),
            snapshot.binding.external_key,
        )
        result = persist_import(store, replace(snapshot, binding=replace(snapshot.binding, binding_id=binding.id)))
        if result.company_created or result.offer_created or result.offer_id != offer.id:
            fail(f"Unexpected write for supplemental evidence: {record['key']}")
        return
    for index, snapshot in enumerate(snapshots):
        result = persist_import(store, snapshot)
        if (result.company_created, result.offer_created, result.binding_created) != (index == 0, index == 0, True):
            fail(f"Unexpected existing identity: {record['key']}")


def expected_witnesses(snapshot):
    return (
        len(snapshot.facts) + len(snapshot.company_facts) + len(snapshot.identifiers)
        + sum(len(rule.facts) for rule in snapshot.delivery)
    )


def existing_rows(session, batch, spec, version):
    source = session.scalar(select(db.Source).where(db.Source.code == spec.code))
    if source is None or (
        source.adapter, set(source.allowed_hosts), source.kind, source.crawl_mode
    ) != (spec.adapter, set(spec.allowed_hosts), spec.kind, spec.crawl_mode):
        fail("The stored source registration does not match the batch")
    bindings = {
        key.external_key: session.get(db.SourceBinding, key.binding_id)
        for key in session.scalars(select(db.SourceBindingKey).where(db.SourceBindingKey.source_id == source.id))
    }
    if bindings.keys() != {snap.binding.external_key for _, snapshots in batch for snap in snapshots}:
        fail("Stored binding keys differ from the batch")
    stored_witnesses = Counter(session.scalars(
        select(db.FactEvidence.source_binding_id)
        .join(db.SourceBinding)
        .where(db.SourceBinding.source_id == source.id, db.FactEvidence.adapter_version == version)
    ))
    results = []
    for record, snapshots in batch:
        primary = bindings[record["key"]]
        offer = session.get(db.Offer, primary.offer_id)
        product = offer.supplier_product
        company = product.company
        if (
            offer.category_id != UUID(record["category_id"]) or product.name != record["product"]
            or company.name != record["company"] or company.legal_name != record.get("legal_name")
            or company.publication_status != "published"
        ):
            fail(f"Stored offer differs from the batch: {record['key']}")
        existing_offer_key = record.get("existing_offer_key")
        if existing_offer_key and offer.id != initial_offer(session, existing_offer_key)[1].id:
            fail(f"Supplemental evidence points to a different offer: {record['key']}")
        for snapshot in snapshots:
            binding = bindings[snapshot.binding.external_key]
            if (
                binding.offer_id != offer.id or binding.current_url != snapshot.page_url
                or binding.last_success_at != snapshot.observed_at
                or stored_witnesses[binding.id] != expected_witnesses(snapshot)
            ):
                fail(f"Stored evidence differs from the batch: {snapshot.binding.external_key}")
        results.append({
            "key": record["key"], "category": record["category"], "company_id": str(company.id),
            "offer_id": str(offer.id), "product_id": str(product.id),
        })
    if any(len({result[key] for result in results}) != len(results) for key in ("company_id", "offer_id")):
        fail("The batch no longer has one distinct company and offer per record")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", choices=PACKS, default="initial")
    parser.add_argument("--apply", action="store_true", help="Commit the batch. Default is rollback.")
    args = parser.parse_args()
    source, filename = PACKS[args.batch]
    data = Path(__file__).with_name(filename).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    version = f"{source}:{digest[:16]}"
    pack = json.loads(data)
    records = pack["records"]
    batch = [(record, tuple(pack_snapshots(record, source, version))) for record in records]
    if not batch or len({record["key"] for record in records}) != len(records):
        fail("Expected a nonempty batch with distinct keys")
    hosts = tuple(sorted({urlsplit(snap.page_url).hostname for _, pages in batch for snap in pages}))
    spec = SourceSpec(source, "catalog-expansion-static", hosts, crawl_mode="disabled")
    engine = create_db_engine(URL.create(
        "postgresql+psycopg", port=54832, database=DATABASE, query={"host": SOCKET},
    ))
    try:
        with Session(engine) as session:
            check_database(session)
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            lock_source_imports(session)
            check_categories(session, batch)
            before = totals(session)
            exists = session.scalar(select(db.Source.id).where(db.Source.code == source)) is not None
            geography(session, pack, exists)
            if not exists:
                check_new_companies(session, batch)
                store = SourceStore(session, spec)
                for record, snapshots in batch:
                    persist_record(session, store, record, snapshots)
            rows = existing_rows(session, batch, spec, version)
            after = totals(session)
            new = 0 if exists else sum(not record.get("existing_offer_key") for record in records)
            if any(after[key] - before[key] != new for key in ("companies", "offers")):
                fail("Unexpected company or offer count during import")
            if args.apply and not exists:
                session.commit()
            else:
                session.rollback()
            print(json.dumps({
                "database": DATABASE, "revision": "0008", "batch": args.batch, "data_sha256": digest,
                "mode": "already-loaded" if exists else "committed" if args.apply else "rollback",
                "before": before, "transaction_after": after,
                "new_companies": new, "new_offers": new, "rows": rows,
            }, ensure_ascii=False, indent=2))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
