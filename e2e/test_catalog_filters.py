"""Buyer-facing search and filter regressions in the public catalog."""

import re
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import Page, Response, expect

from e2e.stand import Stand
from e2e.ui import search, sign_in, sign_out, supplier_row


def catalog_response(response: Response) -> bool:
    return response.request.method == "GET" and urlsplit(response.url).path == "/api/suppliers"


def test_catalog_quantity_default_and_lower_bound(page: Page):
    with page.expect_response(catalog_response) as initial:
        page.goto("/")
    assert initial.value.ok
    assert "quantity" not in parse_qs(urlsplit(initial.value.url).query)
    amount = page.get_by_role("spinbutton", name="Количество", exact=True)
    find = page.get_by_role("button", name="Найти", exact=True)
    expect(amount).to_have_value("1")
    with page.expect_response(catalog_response) as default_search:
        find.click()
    assert default_search.value.ok
    assert parse_qs(urlsplit(default_search.value.url).query)["quantity"] == ["1"]
    amount.press("ArrowDown")
    expect(amount).to_have_value("0")
    amount.press("ArrowDown")
    expect(amount).to_have_value("0")
    amount.fill("-2.5")
    expect(amount).to_have_value("0")
    for value in ("0", "1.5", ""):
        amount.fill(value)
        with page.expect_response(catalog_response) as applied:
            find.click()
        assert applied.value.ok
        params = parse_qs(urlsplit(applied.value.url).query)
        assert params.get("quantity") == ([value] if value else None)
        assert params.get("quantity_unit") == (["kg"] if value else None)
        page.reload()
        expect(find).to_be_enabled()
        expect(amount).to_have_value(value)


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
