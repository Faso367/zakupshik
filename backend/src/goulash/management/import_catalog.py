"""Fetch the approved flour pilot and optionally import it into PostgreSQL."""

import argparse
import json

from goulash.application.import_catalog import SourceError, prepare_import
from goulash.bootstrap import Settings, create_db_engine, create_session_factory
from goulash.infrastructure.postgres.source_store import SourceStore
from goulash.infrastructure.sources.http import HttpClient
from goulash.infrastructure.sources.pilot import PILOT_ADAPTERS, PILOT_BINDINGS


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Fetch and parse the pilot without a database")
    args = parser.parse_args()
    engine = None if args.check_only else create_db_engine(Settings.from_env().database_url)
    sessions = create_session_factory(engine) if engine is not None else None
    clients = {}
    failed = False
    try:
        for spec, binding in PILOT_BINDINGS:
            try:
                if spec.code not in clients:
                    clients[spec.code] = HttpClient(spec.allowed_hosts)
                snapshot = prepare_import(binding, clients[spec.code], PILOT_ADAPTERS[spec.adapter])
                result = {
                    "source": spec.code, "external_key": binding.external_key,
                    "company": snapshot.company_name, "product": snapshot.product_name,
                    "url": snapshot.page_url, "observed_at": snapshot.observed_at.isoformat(),
                    "facts": [item.kind for item in snapshot.facts],
                    "delivery_territories": [area.territory_code for area in snapshot.delivery],
                    "contact_kinds": sorted({contact.kind for contact in snapshot.contacts}),
                }
                if sessions is not None:
                    with sessions.begin() as session:
                        imported = SourceStore(session, spec).persist(snapshot)
                    result.update(company_id=str(imported.company_id), offer_id=str(imported.offer_id),
                                  company_created=imported.company_created, company_changed=imported.company_changed,
                                  offer_created=imported.offer_created, binding_created=imported.binding_created)
                print(json.dumps(result, ensure_ascii=False))
            except SourceError as exc:
                failed = True
                print(json.dumps({"source": spec.code, "external_key": binding.external_key, "url": binding.url,
                                  "error": exc.code, "http_status": exc.http_status, "message": str(exc)},
                                 ensure_ascii=False))
    finally:
        if engine is not None:
            engine.dispose()
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
