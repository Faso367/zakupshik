"""Public purchase suggestions through FastAPI and an isolated PostgreSQL catalog."""

from uuid import UUID

from goulash.infrastructure.postgres.catalog_models import Category, Company, Offer, SupplierProduct

SUGGESTIONS_PATH = "/api/purchase-items"


def test_purchase_items_returns_ranked_public_suggestions_to_a_guest(client, db):
    flour = Category(name="Мука", normalized_name="мука")
    product = SupplierProduct(name="Пшеничная мука", offers=[
        Offer(category=flour, warehouse="Восточный"), Offer(category=flour, warehouse="Западный"),
    ])
    public = Company(name="Опубликованный поставщик", publication_status="published", products=[product])
    private = Company(name="Черновик поставщика", products=[
        SupplierProduct(name="Мука скрытого поставщика", offers=[Offer(category=flour)]),
    ])
    db.add_all([public, private])
    db.commit()

    category_item = {"kind": "category", "category_id": str(flour.id), "product_id": None,
                     "label": "Мука", "category_name": "Мука", "supplier_name": None}
    product_item = {"kind": "product", "category_id": str(flour.id), "product_id": str(product.id),
                    "label": "Пшеничная мука", "category_name": "Мука", "supplier_name": public.name}

    response = client.get(SUGGESTIONS_PATH, params={"q": "  ПШЕНИЧНАЯ МУКА  "})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"items": [product_item, category_item]}

    # The exact category comes first. The same product at two warehouses is one suggestion.
    assert client.get(SUGGESTIONS_PATH, params={"q": "мука"}).json() == {"items": [category_item, product_item]}
    assert client.get(SUGGESTIONS_PATH, params={"q": "мука", "limit": 1}).json() == {"items": [category_item]}
    missing = client.get(SUGGESTIONS_PATH, params={"q": "экзотический фрукт"})
    assert missing.status_code == 200
    assert missing.json() == {"items": []}


def test_purchase_items_distinguishes_same_named_products_by_supplier(client, db):
    flour = Category(name="Мука", normalized_name="мука")
    product_label = "Пшеничная мука"
    first_id, second_id, private_id = (UUID(int=value) for value in (1, 2, 3))
    # Reverse alphabetical supplier order to exercise the existing UUID tie-breaker.
    for product_id, supplier_name, status in (
        (first_id, "Яровой", "published"), (second_id, "Агро", "published"), (private_id, "Скрытый", "draft"),
    ):
        product = SupplierProduct(id=product_id, name=product_label, offers=[Offer(category=flour)])
        db.add(Company(name=supplier_name, publication_status=status, products=[product]))
    db.commit()

    response = client.get(SUGGESTIONS_PATH, params={"q": product_label})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [(item["kind"], item["category_id"], item["label"], item["product_id"], item["supplier_name"])
            for item in items] == [
        ("product", str(flour.id), product_label, str(first_id), "Яровой"),
        ("product", str(flour.id), product_label, str(second_id), "Агро"),
        ("category", str(flour.id), "Мука", None, None),
    ]


def test_purchase_items_rejects_invalid_query_and_limit(client):
    invalid = (
        ({}, "q"), ({"q": " \t "}, "q"), ({"q": "я" * 81}, "q"), ({"q": "мука\x00"}, "q"),
        ({"q": "мука", "limit": 0}, "limit"), ({"q": "мука", "limit": 101}, "limit"),
        ({"q": "мука", "limit": "abc"}, "limit"),
    )
    for params, field in invalid:
        response = client.get(SUGGESTIONS_PATH, params=params)
        assert response.status_code == 422, response.text
        assert response.headers["cache-control"] == "no-store"
        error = response.json()["error"]
        assert error["code"] == "validation_error"
        assert {item["field"] for item in error["fields"]} == {field}
