"""Buyer-facing search and filter regressions in the public catalog."""

import re
from urllib.parse import parse_qs, urlencode, urlsplit

from uuid import UUID

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from goulash.infrastructure.postgres.catalog_models import DeliveryRule, Fact

from playwright.sync_api import Page, Response, expect

from e2e.stand import Stand
from e2e.ui import search, sign_in, sign_out, supplier_row


def catalog_response(response: Response) -> bool:
    return response.request.method == "GET" and urlsplit(response.url).path == "/api/suppliers"


def test_catalog_quantity_default_and_lower_bound(page: Page):
    with page.expect_response(catalog_response) as initial:
        page.goto("/")
    assert initial.value.ok
    assert parse_qs(urlsplit(initial.value.url).query)["quantity"] == ["1"]
    amount = page.get_by_role("spinbutton", name="Количество", exact=True)
    expect(page.get_by_role("button", name="Найти", exact=True)).to_have_count(0)
    expect(amount).to_have_value("1")
    with page.expect_response(catalog_response) as zero:
        amount.press("ArrowDown")
        amount.press("ArrowDown")
        amount.fill("-2.5")
    assert zero.value.ok
    assert parse_qs(urlsplit(zero.value.url).query)["quantity"] == ["0"]
    expect(amount).to_have_value("0")
    expect(amount).to_be_focused()

    requests = []
    page.on("request", lambda r: requests.append(r.url) if urlsplit(r.url).path == "/api/suppliers" else None)
    with page.expect_response(catalog_response) as typed:
        amount.fill("")
        amount.press_sequentially("500", delay=20)
    assert typed.value.ok
    assert [parse_qs(urlsplit(url).query)["quantity"] for url in requests] == [["500"]]
    expect(amount).to_be_focused()

    for value in ("1.5", ""):
        with page.expect_response(catalog_response) as applied:
            amount.fill(value)
        assert applied.value.ok
        params = parse_qs(urlsplit(applied.value.url).query)
        assert params.get("quantity") == ([value] if value else None)
        assert params.get("quantity_unit") == (["kg"] if value else None)
        page.reload()
        expect(amount).to_be_enabled()
        expect(amount).to_have_value(value)


def test_quick_search_region_then_quantity_and_unit(page: Page):
    page.goto("/")
    region = page.get_by_role("combobox", name="Город или регион доставки")
    amount = page.get_by_role("spinbutton", name="Количество")
    unit = page.get_by_role("combobox", name="Единица")
    region.select_option("any")
    with page.expect_response(lambda r: catalog_response(r) and "quantity=500" in r.url) as edited:
        amount.fill("500")
    assert edited.value.ok
    assert parse_qs(urlsplit(edited.value.url).query)["territory_code"] == ["any"]
    with page.expect_response(catalog_response) as changed:
        unit.select_option("t")
    assert parse_qs(urlsplit(changed.value.url).query)["quantity_unit"] == ["t"]
    page.go_back()
    expect(unit).to_have_value("kg")
    expect(amount).to_have_value("500")
    expect(region).to_have_value("any")


def test_incomplete_quantity_retains_applied_amount_on_region_change(page: Page):
    page.goto("/")
    amount = page.get_by_role("spinbutton", name="Количество")
    with page.expect_response(lambda r: catalog_response(r) and "quantity=500" in r.url):
        amount.fill("500")
    amount.press("End")
    amount.press("e")
    assert amount.evaluate("field => field.validity.badInput")
    with page.expect_response(catalog_response) as changed:
        page.get_by_role("combobox", name="Город или регион доставки").select_option("any")
    assert parse_qs(urlsplit(changed.value.url).query)["quantity"] == ["500"]


def test_pickup_route_survives_opening_supplier(page: Page, stand: Stand, demo_data: dict):
    offer_id = demo_data["offers"]["a_east"]["id"]
    engine = create_engine(stand.database_url)
    try:
        with Session(engine) as db, db.begin():
            rule = DeliveryRule(offer_id=UUID(offer_id), method="pickup")
            db.add(rule)
            db.flush()
            db.add(Fact(offer_id=rule.offer_id, delivery_rule_id=rule.id, kind="pickup_minimum",
                        value={"value": 150, "unit": "kg"}))
    finally:
        engine.dispose()
    params = {"category_id": demo_data["categories"]["flour"]["id"], "delivery": "pickup",
              "territory_code": "ekaterinburg", "max_free_delivery": "1000"}
    with page.expect_response(catalog_response) as search_result:
        page.goto("/?" + urlencode(params))
    assert "max_free_delivery" not in parse_qs(urlsplit(search_result.value.url).query)
    link = page.locator(f"#delivery-link-{offer_id}")
    expect(link).to_contain_text("Самовывоз")
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/suppliers/" + demo_data["suppliers"]["a"]["id"]) as card:
        link.click()
    offers = [row["offer"] for product in card.value.json()["products"] for row in product["offers"]]
    selected = next(offer for offer in offers if offer["id"] == offer_id)
    assert selected["delivery"]["method"] == "pickup"
    assert selected["minimum_order"]["value"] == 150
    assert any(option["method"] == "supplier" for option in selected["delivery_options"])
    expect(page.locator(f'section[aria-labelledby="delivery-{offer_id}"] p').first).to_have_text("Самовывоз")


def contact_filtered_response(response: Response) -> bool:
    return catalog_response(response) and parse_qs(urlsplit(response.url).query).get("contact_status") == ["in_contact"]


def apply_contact_filter(page: Page, *, free_delivery_limit: str | None = None) -> None:
    page.get_by_role("button", name=re.compile(r"^Фильтры(?:\s|$)")).click()
    panel = page.get_by_role("complementary", name="Фильтры поставщиков")
    panel.get_by_role("combobox", name="Статус общения", exact=True).select_option(label="На связи")
    if free_delivery_limit is not None:
        panel.get_by_label("Порог бесплатной доставки до, ₽", exact=True).fill(free_delivery_limit)
    with page.expect_response(contact_filtered_response) as result:
        panel.get_by_role("button", name="Применить фильтры", exact=True).click()
    assert result.value.ok


def test_catalog_contact_filter_reloads_after_status_is_saved(page: Page, stand: Stand, demo_data: dict):
    supplier = demo_data["suppliers"]["a"]["name"]
    product = demo_data["products"]["a_flour"]
    row = supplier_row(page, supplier)
    page.goto("/")
    sign_in(page, stand, "anna")
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    apply_contact_filter(page)

    with page.expect_response(contact_filtered_response) as reloaded:
        page.reload()
    assert reloaded.value.ok
    expect(row).to_be_visible()

    status = row.get_by_role("combobox", name=f"Статус общения: {supplier}, {product['name']}", exact=True)
    expect(status).to_have_value("in_contact")
    with page.expect_response(lambda response: response.request.method == "PUT"
                              and urlsplit(response.url).path == f"/api/supplier-products/{product['id']}/contact-status") as saved:
        status.select_option("no_response")
    assert saved.value.ok
    expect(row).to_have_count(0)
    expect(page.get_by_role("heading", name="Совпадений нет")).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["contact_status"] == ["in_contact"]


def test_catalog_discards_contact_filter_across_buyers(page: Page, stand: Stand, demo_data: dict):
    supplier = demo_data["suppliers"]["a"]["name"]
    row = supplier_row(page, supplier)
    page.goto("/")
    sign_in(page, stand, "anna")
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    apply_contact_filter(page, free_delivery_limit="20000")
    expect(row).to_be_visible()
    old_url = urlsplit(page.url)
    old_return = f"{old_url.path}?{old_url.query}"
    public_params = parse_qs(old_url.query)
    del public_params["contact_status"]
    assert public_params == {
        "category_id": [demo_data["categories"]["flour"]["id"]],
        "territory_code": ["ekaterinburg"], "quantity": ["500"], "quantity_unit": ["kg"],
        "max_free_delivery": ["20000"],
    }

    def assert_public_read(response: Response) -> None:
        assert response.status == 200
        assert parse_qs(urlsplit(response.url).query) == public_params
        expect(page).not_to_have_url(re.compile(r"[?&]contact_status="))
        assert parse_qs(urlsplit(page.url).query) == public_params
        expect(row).to_be_visible()

    with page.expect_response(catalog_response) as guest:
        sign_out(page)
    assert_public_read(guest.value)

    # A stale return link can carry the previous buyer's private parameter into sign-in.
    page.goto("/login?" + urlencode({"returnTo": old_return}))
    with page.expect_response(catalog_response) as boris:
        sign_in(page, stand, "boris")
    assert_public_read(boris.value)
    product = demo_data["products"]["a_flour"]["name"]
    expect(row.get_by_role("combobox", name=f"Статус общения: {supplier}, {product}", exact=True)).to_have_value("no_response")
