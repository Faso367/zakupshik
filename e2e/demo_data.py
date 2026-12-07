"""Map the public contract examples to the PostgreSQL catalog models."""

import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from goulash.infrastructure.postgres import catalog_models as db
from goulash.infrastructure.postgres.catalog_store import normalize_category_name
from goulash.infrastructure.postgres.comments import public_comments
from goulash.infrastructure.postgres.negotiations import contact_status_rows
from goulash.infrastructure.postgres.session import buyers

ROOT = Path(__file__).resolve().parents[1]


def load_demo_data() -> dict:
    data = json.loads((ROOT / "contracts/examples/fixtures.json").read_text(encoding="utf-8"))
    observed_at = data["suppliers"]["a"]["updated_at"]
    data["suppliers"]["c"] = {
        **data["suppliers"]["a"], "id": "30000000-0000-4000-8000-000000000003",
        "name": "Поставщик В", "source_url": "https://c.example/flour",
    }
    data["products"]["c_flour"] = {
        **data["products"]["b_flour"], "id": "40000000-0000-4000-8000-000000000004",
        "supplier_id": data["suppliers"]["c"]["id"],
    }
    data["evidence"]["c_flour"] = {
        "url": data["suppliers"]["c"]["source_url"], "observed_at": observed_at,
        "quote": "От 250 кг. Доставляем по Челябинску.",
    }
    c_evidence = {"$ref": "#/evidence/c_flour"}
    data["offers"]["c_flour"] = {
        **data["offers"]["b_flour"], "id": "50000000-0000-4000-8000-000000000005",
        "supplier_product_id": data["products"]["c_flour"]["id"],
        "minimum_order": {"value": 250, "unit": "kg", "evidence": c_evidence},
        "delivery": {
            "method": "supplier", "territory_codes": ["chelyabinsk"], "excluded_territory_codes": ["ekaterinburg"],
            "evidence": c_evidence, "tariff": None, "free_delivery_from": None, "lead_time": None,
            "schedule": None, "pickup": None,
        },
    }
    data["territories"] = {
        "ekaterinburg": "Екатеринбург", "chelyabinsk": "Челябинск",
    }
    data["contact_statuses"] = {
        "anna": {"a_flour": "in_contact", "a_sugar": "declined", "c_flour": "in_contact"},
        "boris": {"a_flour": "no_response", "a_sugar": "not_contacted"},
    }
    data["verified_at"] = observed_at
    return data


def seed(session: Session, data: dict, password_hashes: dict[str, bytes]) -> None:
    session.execute(buyers.insert(), [
        {"id": UUID(row["id"]), "username": login, "display_name": row["display_name"],
         "password_hash": password_hashes[login]}
        for login, row in data["buyers"].items()
    ])
    categories = {
        row["id"]: db.Category(id=UUID(row["id"]), name=row["name"], normalized_name=normalize_category_name(row["name"]))
        for row in data["categories"].values()
    }
    companies = {
        row["id"]: db.Company(id=UUID(row["id"]), name=row["name"], publication_status="published",
                              verification_status=row["verification"])
        for row in data["suppliers"].values()
    }
    products = {
        row["id"]: db.SupplierProduct(id=UUID(row["id"]), name=row["name"], company=companies[row["supplier_id"]])
        for row in data["products"].values()
    }
    territories = {
        code: db.Territory(code=code, name=name, kind="city")
        for code, name in data["territories"].items()
    }
    source = db.Source(code="e2e", adapter="fixture", kind="supplier",
                       allowed_hosts=["a.example", "b.example", "c.example"], crawl_mode="manual")
    session.add_all([*categories.values(), *companies.values(), *products.values(), *territories.values(), source])
    session.flush()

    for item in data["suppliers"].values():
        session.add(db.SourceBinding(
            source=source, company=companies[item["id"]], current_url=item["source_url"],
            last_success_at=datetime.fromisoformat(item["updated_at"]),
        ))
    contact = data["contact_a"]
    session.add(db.Contact(company=companies[data["suppliers"]["a"]["id"]], kind=contact["kind"],
                           value=contact["value"], source_url=contact["source_url"]))
    office = data["evidence"]["b_office"]
    b_company = companies[data["suppliers"]["b"]["id"]]
    office_source = db.SourceBinding(source=source, company=b_company, current_url=office["url"])
    office_at = datetime.fromisoformat(office["observed_at"])
    session.add(db.Fact(
        company=b_company, kind="office_address", value="Екатеринбург, ул. Примерная, 2", last_confirmed_at=office_at,
        evidence=[db.FactEvidence(source_binding=office_source, url=office["url"], excerpt=office["quote"],
                                  observed_at=office_at, adapter_version="e2e")],
    ))

    category_ids = {row["id"]: row["category_id"] for row in data["products"].values()}
    for item in data["offers"].values():
        product_id = item["supplier_product_id"]
        offer = db.Offer(id=UUID(item["id"]), supplier_product=products[product_id],
                         category=categories[category_ids[product_id]], warehouse=item["warehouse"])
        session.add(offer)
        add_offer_facts(session, data["evidence"], territories, source, offer, item)

    session.flush()
    comment = data["comment"]
    session.execute(public_comments.insert().values(
        id=UUID(comment["id"]), supplier_id=UUID(comment["supplier_id"]), text=comment["text"],
        submission_key=comment["id"], rate_actor="fixture", created_at=datetime.fromisoformat(comment["created_at"]),
    ))
    session.execute(contact_status_rows.insert(), [
        {"buyer_id": UUID(data["buyers"][login]["id"]), "supplier_product_id": UUID(data["products"][key]["id"]),
         "status": status, "updated_at": datetime.fromisoformat(data["verified_at"])}
        for login, statuses in data["contact_statuses"].items() for key, status in statuses.items()
    ])


def add_offer_facts(session, evidence, territories, source, offer, item) -> None:
    bindings: dict[str, db.SourceBinding] = {}

    def add_fact(kind, value, reference, rule=None) -> None:
        key = reference["$ref"].removeprefix("#/evidence/")
        witness = evidence[key]
        url = witness["url"]
        if url not in bindings:
            bindings[url] = db.SourceBinding(source=source, offer=offer, current_url=url)
        observed = datetime.fromisoformat(witness["observed_at"])
        session.add(db.Fact(
            offer=offer, delivery_rule_id=rule.id if rule is not None else None,
            kind=kind, value=value, last_confirmed_at=observed,
            evidence=[db.FactEvidence(source_binding=bindings[url], url=url, excerpt=witness["quote"],
                                      observed_at=observed, adapter_version="e2e")],
        ))

    for kind in ("minimum_order", "price", "documents"):
        entry = item[kind]
        if entry and "evidence" in entry:
            value = {key: val for key, val in entry.items() if key not in {"evidence", "kg_per_bag"}}
            add_fact(kind, value, entry["evidence"])
    if minimum := item["minimum_order"]:
        if "kg_per_bag" in minimum:
            add_fact("package_weight", {"value": minimum["kg_per_bag"], "unit": "kg"}, minimum["evidence"])

    delivery = item["delivery"]
    if delivery is None:
        return
    for code in delivery["excluded_territory_codes"]:
        rule = db.DeliveryRule(offer=offer, territory=territories[code], method="supplier_delivery", is_excluded=True)
        session.add(rule)
        session.flush()
        add_fact("delivery_coverage", True, delivery["evidence"], rule)
    for code in delivery["territory_codes"]:
        rule = db.DeliveryRule(offer=offer, territory=territories[code], method="supplier_delivery")
        session.add(rule)
        session.flush()
        add_fact("delivery_coverage", True, delivery["evidence"], rule)
        for key, entry in {
            "delivery_tariff": delivery["tariff"], "delivery_schedule": delivery["schedule"],
        }.items():
            if entry is not None:
                add_fact(key, {k: v for k, v in entry.items() if k != "evidence"}, entry["evidence"], rule)
        if threshold := delivery["free_delivery_from"]:
            add_fact("free_delivery_threshold", {
                "value": threshold["value"], "unit": threshold["unit"], "caveat": threshold["qualification"],
            }, threshold["evidence"], rule)
        if lead := delivery["lead_time"]:
            add_fact("delivery_lead_time", {
                "maximum": lead["max"], "unit": lead["unit"], "starts_at": lead["start"], "ends_at": lead["end"],
            }, lead["evidence"], rule)
