"""Verify the imported batches through the public loopback catalog API."""

import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

ORIGIN = "http://localhost:62776"
YOGURT = "ccaca6e0-e9d7-4a84-89ce-76f06bef6059"
FLOUR = "49916dc8-875c-416d-b114-3cc51855c3b9"
TEOS = "Йогурт «Савушкин Teos» греческий натуральный 2%, 140 г"
HERE = Path(__file__).parent


def read(path, params=None):
    query = "?" + urlencode(params) if params else ""
    with urlopen(ORIGIN + "/api/" + path + query, timeout=10) as response:
        return json.load(response)


def catalog(category, territory, quantity=None, **filters):
    context = {"category_id": category, "territory_code": territory}
    if quantity is not None:
        context.update(quantity=quantity, quantity_unit="kg")
    return read("suppliers", {**context, **filters})["items"]


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def offer_ids(rows):
    return {row["offer"]["id"] for row in rows}


def names(rows):
    return {row["supplier"]["name"] for row in rows}


def main():
    initial = json.loads((HERE / "applied.json").read_text())
    local = json.loads((HERE / "applied-local.json").read_text())
    new = initial["rows"] + [row for row in local["rows"] if row["key"] != "mos-milk-local-routes"]
    check(len({row["company_id"] for row in new}) == len({row["offer_id"] for row in new}) == 16,
          "The receipts do not describe 16 distinct new companies and offers")
    for row in new:
        card = read("suppliers/" + row["company_id"])
        check(any(
            product["product"]["id"] == row["product_id"]
            and any(item["offer"]["id"] == row["offer_id"] for item in product["offers"])
            for product in card["products"]
        ), f"Missing imported offer in supplier card: {row['key']}")

    results = {}
    yogurt_filters = [
        ("base", {}, (9, 7)),
        ("price", {"price_known": "true"}, (8, 7)),
        ("minimum", {"max_minimum": 10000, "minimum_unit": "rub"}, (6, 5)),
        ("confirmed_delivery", {"delivery": "confirmed"}, (2, 1)),
        ("pickup", {"delivery": "pickup"}, (2, 2)),
        ("documents", {"documents": "known"}, (1, 1)),
    ]
    for key, filters, counts in yogurt_filters:
        rows = catalog(YOGURT, "ekaterinburg", 1, **filters)
        actual = len(rows), sum(row["product"]["name"] == TEOS for row in rows)
        check(actual == counts, f"Unexpected Yogurt count in {key}: {actual}, expected {counts}")
        results[key] = {"total": actual[0], "teos": actual[1], "suppliers": sorted(names(rows))}

    check(set(results["confirmed_delivery"]["suppliers"]) == {"Гастрономия в Покровском", "Мос-Милк"},
          "Unexpected verified delivery to Ekaterinburg")
    all_yogurt = catalog(YOGURT, "any", 1)
    alfa = next(row for row in all_yogurt if row["supplier"]["name"] == "Альфа ООО")
    check(alfa["offer"]["documents"]["kind"] == "unknown", "Unsubstantiated Alfa documents")
    check(sum(row["product"]["name"] == TEOS for row in all_yogurt) == 8,
          "Unexpected Teos coverage in Any territory")
    for territory, expected in {
        "moscow": {"Мос-Милк"},
        "moscow-oblast": {"Мос-Милк"},
        "leningrad-oblast": {"Мос-Милк", "ТД «Весна»"},
    }.items():
        check(names(catalog(YOGURT, territory, 1, delivery="confirmed")) == expected,
              f"Unexpected verified delivery in {territory}")

    flour = catalog(FLOUR, "ekaterinburg", 500)
    flour_prices = catalog(FLOUR, "ekaterinburg", 500, price_known="true")
    flour_docs = catalog(FLOUR, "ekaterinburg", 500, documents="linked")
    check((len(flour), len(flour_prices), len(flour_docs)) == (8, 4, 1), "Unexpected Flour counts")
    check(offer_ids(flour_docs) <= offer_ids(flour_prices) <= offer_ids(flour), "Inconsistent Flour subsets")
    check(flour_docs[0]["offer"]["documents"]["url"] == "https://mukomol24.ru/upload/sert522.jpg",
          "Unexpected source document for Flour")
    print(json.dumps({
        "yogurt_ekaterinburg_1_kg": results,
        "flour_ekaterinburg_500_kg": {"base": len(flour), "price": len(flour_prices), "documents_linked": len(flour_docs)},
        "checked_new_company_cards": len(new),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
