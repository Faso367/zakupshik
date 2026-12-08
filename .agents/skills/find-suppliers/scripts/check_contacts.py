"""Check contact evidence in a new catalog-expansion research pack before import."""

import argparse
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from goulash.api.schemas.community import ContactInput


def check(records):
    errors = []
    covered = missing = 0
    for record in records:
        if record.get("existing_offer_key"):
            continue  # Supplemental conditions for a company already in the catalog.
        name = record["company"]
        direct = False
        has_source = False
        for page in record["pages"]:
            url = urlsplit(page.get("url", ""))
            try:
                observed = datetime.fromisoformat(page.get("observed_at", ""))
            except ValueError:
                observed = None
            dated_source = bool(url.scheme in ("https", "http") and url.hostname and observed and observed.tzinfo)
            has_source = has_source or dated_source
            for contact in page.get("contacts", ()):
                if contact.get("kind") not in ("email", "phone"):
                    continue
                try:
                    ContactInput.model_validate(contact)
                except ValueError:
                    errors.append(f"{name} — проверьте значение {contact['kind']}")
                    continue
                if dated_source:
                    direct = True
                else:
                    errors.append(f"{name} — у контакта отсутствует URL страницы или время проверки с часовым поясом")
        if direct:
            covered += 1
        else:
            missing += 1
            if not has_source or not (record.get("contact_note") or "").strip():
                errors.append(f"{name} — нужны прямой контакт или проверенная страница и причина пропуска в contact_note")
    print(f"С телефоном или почтой: {covered}. Без прямого контакта: {missing}.")
    for error in errors:
        print(error)
    return not errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path)
    records = json.loads(parser.parse_args().pack.read_text(encoding="utf-8"))["records"]
    raise SystemExit(0 if check(records) else 1)
