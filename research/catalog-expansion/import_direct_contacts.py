"""Add confirmed contact details to existing companies in the local preview."""

import argparse
import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import HttpUrl
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from goulash.api.schemas.community import ContactInput
from goulash.bootstrap import create_db_engine
from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.source_store import lock_source_imports
from import_preview import DATABASE, SOCKET, check_database


def read(name):
    return json.loads(Path(__file__).with_name(name).read_text())


def add_contacts(session, records):
    owners = {
        row["key"]: UUID(row["company_id"])
        for pack in ("applied.json", "applied-local.json") for row in read(pack)["rows"]
    }
    added = 0
    for record in records:
        company = session.get(db.Company, owners[record["key"]])
        if company is None or company.name != record["company"] or company.publication_status != "published":
            raise ValueError(f"Unexpected company for {record['key']}")
        known = {(contact.kind, contact.value) for contact in company.contacts}
        for item in record["contacts"]:
            entry = ContactInput(kind=item["kind"], value=item["value"])
            observed_at = datetime.fromisoformat(item["observed_at"])
            source_url = HttpUrl(item["source_url"])
            if entry.kind not in ("email", "phone") or observed_at.tzinfo is None or source_url.username or source_url.password:
                raise ValueError(f"Invalid contact evidence for {record['key']}")
            key = (entry.kind, entry.value)
            if key not in known:
                session.add(db.Contact(company=company, kind=entry.kind, value=entry.value,
                                       source_url=str(source_url), observed_at=observed_at))
                known.add(key)
                added += 1
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit the additions. The default is a dry run.")
    args = parser.parse_args()
    engine = create_db_engine(URL.create("postgresql+psycopg", port=54832, database=DATABASE, query={"host": SOCKET}))
    try:
        with Session(engine) as session:
            check_database(session)
            lock_source_imports(session)
            added = add_contacts(session, read("direct-contacts.json")["records"])
            session.flush()
            if args.apply:
                session.commit()
            print(f"{'Added' if args.apply else 'Would add'} {added} contacts to {DATABASE}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
