"""T03 browser checks using the controls a buyer sees."""

import re
from collections.abc import Callable

import pytest
import sqlalchemy as sa
from playwright.sync_api import BrowserContext, Locator, Page, expect

from e2e.stand import Stand
from e2e.ui import offer_button, open_selection, search, selection_count, sign_in, supplier_row

FILTERS = re.compile(r"^Фильтры(?: · \d+)?$")


def tab_to(page: Page, target: Locator) -> None:
    expect(target).to_be_visible()
    for _ in range(80):
        if target.evaluate("element => element === document.activeElement"):
            return
        page.keyboard.press("Tab")
    pytest.fail(f"Tab did not reach {target}")


def expect_visible_focus(target: Locator) -> None:
    expect(target).to_be_focused()
    assert target.evaluate("""element => {
      const style = getComputedStyle(element);
      return element.matches(':focus-visible') && style.outlineStyle !== 'none'
        && parseFloat(style.outlineWidth) > 0;
    }""")


def flour_search(page: Page, stand: Stand, demo_data: dict, base_url: str) -> tuple[str, str]:
    a, b = (demo_data["suppliers"][key]["name"] for key in ("a", "b"))
    page.goto(base_url)
    expect(page.get_by_label("Количество", exact=True)).to_have_value("1")
    sign_in(page, stand, "anna")
    search(page, demo_data["categories"]["flour"]["name"], territory="Екатеринбург", quantity=500)
    expect(supplier_row(page, a)).to_be_visible()
    expect(supplier_row(page, b)).to_be_visible()
    return a, b


def choose_offer(page: Page, demo_data: dict, supplier: str, key: str, *, touch: bool = False) -> None:
    row = supplier_row(page, supplier)
    offer = demo_data["offers"][key]
    product = next(item["name"] for item in demo_data["products"].values() if item["id"] == offer["supplier_product_id"])
    pick = offer_button(row, supplier, product, warehouse=offer["warehouse"])
    expect(pick).to_have_attribute("aria-pressed", "false")
    if touch:
        pick.tap()
    else:
        pick.click()
    chosen = offer_button(row, supplier, product, warehouse=offer["warehouse"], selected=True)
    expect(chosen).to_have_attribute("aria-pressed", "true")

def open_comparison(page: Page, *, touch: bool = False) -> Locator:
    compare = page.get_by_role("link", name="Сравнить", exact=True)
    expect(compare).to_be_visible()
    if touch:
        compare.tap()
    else:
        compare.click()
    expect(page.get_by_role("heading", name="Сравнение поставщиков", exact=True)).to_be_visible()
    return page.get_by_role("region", name="Условия выбранных поставщиков", exact=True)


def test_e09_keyboard_filter_and_category_dialog(page: Page, stand: Stand, base_url: str, demo_data: dict) -> None:
    flour_search(page, stand, demo_data, base_url)
    filters = page.get_by_role("button", name=FILTERS)
    panel = page.get_by_role("complementary", name="Фильтры поставщиков", exact=True)
    expect(filters).to_have_attribute("aria-expanded", "false")
    tab_to(page, filters)
    expect_visible_focus(filters)
    page.keyboard.press("Enter")
    expect(filters).to_have_attribute("aria-expanded", "true")
    expect(panel).to_be_visible()
    expect(panel).to_have_attribute("id", filters.get_attribute("aria-controls") or "")
    expect_visible_focus(panel.get_by_role("combobox", name="Условия доставки", exact=True))
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(filters).to_have_attribute("aria-expanded", "false")
    expect_visible_focus(filters)

    opener = page.get_by_role("button", name="Добавить категорию", exact=True)
    tab_to(page, opener)
    expect_visible_focus(opener)
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Добавить категорию", exact=True)
    field = dialog.get_by_role("textbox", name="Название категории", exact=True)
    expect(dialog).to_be_visible()
    expect_visible_focus(field)
    expect(field).to_have_attribute("required", "")
    submit = dialog.get_by_role("button", name="Добавить", exact=True)
    tab_to(page, submit)
    page.keyboard.press("Enter")
    error = dialog.get_by_role("alert")
    expect(error).to_have_text(re.compile(r"Введите название категории"))
    expect(field).to_have_attribute("aria-invalid", "true")
    expect(field).to_have_accessible_description(re.compile(r"Введите название категории"))
    expect_visible_focus(field)
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect_visible_focus(opener)

    page.keyboard.press("Enter")
    expect(field).to_be_focused()
    page.keyboard.type("Крупы E09")
    page.keyboard.press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("status").filter(has_text="Совпадений нет")).to_be_visible()


@pytest.mark.parametrize("width", [320, 1280])
def test_e10_responsive_pick_filter_delivery_and_compare(
    new_context: Callable[..., BrowserContext], stand: Stand, base_url: str, demo_data: dict, width: int,
) -> None:
    touch = width == 320
    page = new_context(viewport={"width": width, "height": 860}, has_touch=touch).new_page()
    a, b = flour_search(page, stand, demo_data, base_url)
    choose_offer(page, demo_data, a, "a_east", touch=touch)
    choose_offer(page, demo_data, b, "b_flour", touch=touch)
    selection_count(page, 2)

    filters = page.get_by_role("button", name=FILTERS)
    panel = page.get_by_role("complementary", name="Фильтры поставщиков", exact=True)
    tab_to(page, filters)
    expect_visible_focus(filters)
    page.keyboard.press("Enter")
    delivery = panel.get_by_role("combobox", name="Условия доставки", exact=True)
    expect(delivery).to_be_focused()
    delivery.select_option(label="Зона доставки подтверждена источником")
    panel.get_by_role("button", name="Применить фильтры", exact=True).click()
    expect(panel).to_be_hidden()
    expect(supplier_row(page, b)).to_be_hidden()
    selection_count(page, 2)
    filters.click()
    panel.get_by_role("button", name="Сбросить", exact=True).click()
    expect(supplier_row(page, b)).to_be_visible()

    delivery_link = supplier_row(page, a).get_by_role("link", name=f"Подробнее о доставке: {a}", exact=True)
    expect(delivery_link).to_be_visible()
    if touch:
        delivery_link.tap()
    else:
        delivery_link.click()
    expect(page.get_by_role("heading", name=a, exact=True)).to_be_visible()
    flour = demo_data["products"]["a_flour"]["name"]
    east = demo_data["offers"]["a_east"]["warehouse"]
    west = demo_data["offers"]["a_west"]["warehouse"]
    sugar = demo_data["products"]["a_sugar"]["name"]
    flour_toggle = page.get_by_role("button", name=flour, exact=True)
    sugar_toggle = page.get_by_role("button", name=sugar, exact=True)
    delivery_heading = page.get_by_role("heading", name=f"Доставка · {flour} · {east}", exact=True)
    west_delivery = page.get_by_role("heading", name=f"Доставка · {flour} · {west}", exact=True)
    sugar_delivery = page.get_by_role("heading", name=f"Доставка · {sugar}", exact=True)
    expect(delivery_heading).to_be_focused()
    expect(delivery_heading).to_be_in_viewport()
    expect(west_delivery).to_be_visible()
    expect(sugar_delivery).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
    expect(page.get_by_role("button", name=re.compile(r"^Свернуть товар"))).to_have_count(0)
    flour_toggle.press("Enter")
    expect_visible_focus(flour_toggle)
    expect(flour_toggle).to_have_attribute("aria-expanded", "false")
    expect(delivery_heading).to_be_hidden()
    expect(west_delivery).to_be_hidden()
    expect(sugar_delivery).to_be_visible()
    page.keyboard.press("Space")
    expect(flour_toggle).to_have_attribute("aria-expanded", "true")
    expect(west_delivery).to_be_visible()
    sugar_toggle.click()
    expect(sugar_delivery).to_be_hidden()
    expect(delivery_heading).to_be_visible()
    page.get_by_role("link", name="Назад к списку", exact=True).click()
    expect(delivery_link).to_be_focused()
    selection_count(page, 2)

    comments_link = supplier_row(page, a).get_by_role("link", name=re.compile(rf"^Комментарии: {re.escape(a)},"))
    comments_link.click()
    expect(page.get_by_role("textbox", name="Публичный комментарий", exact=True)).to_be_focused()
    expect(flour_toggle).to_have_attribute("aria-expanded", "true")
    page.get_by_role("link", name="Назад к списку", exact=True).click()
    expect(comments_link).to_be_focused()
    open_selection(page)

    selected_delivery = supplier_row(page, a).get_by_role('link', name=f'Подробнее о доставке: {a}', exact=True)
    selected_delivery.click()
    expect(page.get_by_role('heading', name=a, exact=True)).to_be_visible()
    expect(delivery_heading).to_be_focused()
    page.get_by_role('link', name='В подборку', exact=True).click()
    expect(selected_delivery).to_be_focused()

    region = open_comparison(page, touch=touch)
    table = region.get_by_role("table")
    for name in (a, b):
        expect(table.get_by_role("columnheader", name=name, exact=True)).to_be_visible()
    viewport_width, page_width = page.evaluate("""() => [
      document.documentElement.clientWidth, document.documentElement.scrollWidth
    ]""")
    assert region.evaluate("element => element.clientWidth <= document.documentElement.clientWidth")
    if touch:
        assert region.evaluate("element => element.scrollWidth > element.clientWidth")
        tab_to(page, region)
        expect_visible_focus(region)
        page.keyboard.press("ArrowRight")
        page.wait_for_function("document.activeElement?.scrollLeft > 0", timeout=5000)
    assert page_width == viewport_width, f"Page has horizontal overflow: {page_width}px at {viewport_width}px"
    assert page.evaluate("window.scrollX === 0")

    table.get_by_role("link", name=east, exact=True).click()
    offer_id = demo_data["offers"]["a_east"]["id"]
    expect(page.locator(f"#offer-{offer_id}")).to_be_focused()
    expect(flour_toggle).to_have_attribute("aria-expanded", "true")
    expect(west_delivery).to_be_visible()
    page.get_by_role("link", name="К сравнению", exact=True).click()
    expect(table.get_by_role("link", name=east, exact=True)).to_be_focused()


@pytest.mark.parametrize("width", [320, 1280])
def test_c05_direct_offer_deep_links(
    new_context: Callable[..., BrowserContext], stand: Stand, demo_data: dict, width: int,
) -> None:
    page = new_context(viewport={"width": width, "height": 860}).new_page()
    supplier = demo_data["suppliers"]["a"]["id"]
    merged = demo_data["suppliers"]["b"]["id"]
    east_id, west_id, sugar_id = (demo_data["offers"][key]["id"] for key in ("a_east", "a_west", "a_sugar"))
    flour, sugar = (demo_data["products"][key]["name"] for key in ("a_flour", "a_sugar"))
    east, west = (demo_data["offers"][key]["warehouse"] for key in ("a_east", "a_west"))
    east_toggle = page.get_by_role("button", name=f"{flour} · {east}", exact=True)
    west_toggle = page.get_by_role("button", name=f"{flour} · {west}", exact=True)
    sugar_toggle = page.get_by_role("button", name=sugar, exact=True)
    details = page.locator("button[aria-controls^='offer-']")

    page.goto(f"/suppliers/{supplier}")
    expect(page.locator(".offerDetails h3").first).to_have_text(east)
    expect(page.get_by_role("heading", name=f"Доставка · {flour} · {west}", exact=True)).to_be_visible()
    expect(sugar_toggle).to_have_attribute("aria-expanded", "true")

    page.goto(f"/suppliers/{supplier}#offer-{sugar_id}")
    expect(page.locator(f"#offer-{sugar_id}")).to_be_focused()
    expect(page.locator(".offerDetails h3").first).to_have_text(east)
    expect(sugar_toggle).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_role("heading", name=f"Доставка · {flour} · {east}", exact=True)).to_be_visible()

    engine = sa.create_engine(stand.database_url)
    try:
        with engine.begin() as db:
            db.execute(sa.text(
                "UPDATE companies SET publication_status = 'merged', merged_into_id = :supplier WHERE id = :merged",
            ), {"supplier": supplier, "merged": merged})
    finally:
        engine.dispose()

    query = f"offer_id={east_id}&from_action=delivery&from=order&order_id={supplier}&variant_id={merged}"
    page.goto(f"/suppliers/{merged}?{query}#delivery-{west_id}")
    expect(page).to_have_url(re.compile(rf"/suppliers/{supplier}\?{query}#delivery-{west_id}$"))
    expect(details.first).to_have_accessible_name(f"{flour} · {west}")
    expect(west_toggle).to_have_attribute("aria-expanded", "true")
    expect(east_toggle).to_have_attribute("aria-expanded", "false")
    delivery = page.get_by_role("heading", name=f"Доставка · {flour} · {west}", exact=True)
    expect(delivery).to_be_focused()
    expect(delivery).to_be_in_viewport()
    expect(page.get_by_role("link", name="К смете", exact=True)).to_have_attribute(
        "href", f"/orders/{supplier}?variant_id={merged}",
    )

    page.goto(f"/suppliers/{supplier}?offer_id={west_id}&from_action=delivery&from=order&order_id=invalid")
    expect(delivery).to_be_focused()
    expect(page.get_by_role("link", name="Назад к списку", exact=True)).to_be_visible()


def comparison_cell(page: Page, table: Locator, label: str, company: str) -> Locator:
    column = table.get_by_role("columnheader", name=company, exact=True)
    expect(column).to_be_visible()
    column_index = column.evaluate("header => header.cellIndex")
    assert column_index > 0
    row = table.get_by_role("row").filter(has=page.get_by_role("rowheader", name=label, exact=True))
    return row.get_by_role("cell").nth(column_index - 1)


def test_e11_compare_flour_by_roles(page: Page, stand: Stand, base_url: str, demo_data: dict) -> None:
    a, b = flour_search(page, stand, demo_data, base_url)
    choose_offer(page, demo_data, a, "a_east")
    choose_offer(page, demo_data, b, "b_flour")
    selection_count(page, 2)
    open_selection(page)
    table = open_comparison(page).get_by_role("table")
    expect(table.get_by_role("columnheader")).to_have_count(3)

    expect(table.get_by_role("rowheader", name=demo_data["products"]["a_flour"]["name"], exact=True)).to_be_visible()
    minimum_a = demo_data["offers"]["a_east"]["minimum_order"]["value"]
    assert demo_data["offers"]["b_flour"]["minimum_order"] is None
    expect(comparison_cell(page, table, "Мин. партия", a)).to_contain_text(re.compile(rf"^\s*{minimum_a}\s+кг(?:\s|$)"))
    expect(comparison_cell(page, table, "Мин. партия", b)).to_have_text("Уточнить")
    expect(comparison_cell(page, table, "Для этой закупки", b)).to_have_text("Объём и территория не заданы")

    for key, name in (("a", a), ("b", b)):
        source = comparison_cell(page, table, "Первоисточник", name).get_by_role(
            "link", name="Источник поставщика", exact=True,
        )
        expect(source).to_be_visible()
        expect(source).to_have_attribute("href", demo_data["suppliers"][key]["source_url"])


@pytest.mark.parametrize("width", [320, 1280])
def test_quick_search_combines_categories_prefixes_and_synonyms(page: Page, width: int):
    page.set_viewport_size({"width": width, "height": 860})
    page.goto("/")
    form = page.locator("form").filter(has=page.get_by_role("heading", name="Быстрый поиск"))
    category = form.get_by_role("combobox", name="Категория товара")
    expect(form.get_by_label("Количество", exact=True)).to_be_visible()
    expect(form.get_by_label("Единица", exact=True)).to_be_visible()
    category.click()
    expect(form.get_by_role("option", name="Упаковка")).to_be_visible()
    category.fill("сах")
    expect(form.get_by_role("option", name="Сахар")).to_be_visible()
    category.press("ArrowDown")
    category.press("Enter")
    expect(category).to_have_value("Сахар")
    form.get_by_label("Количество", exact=True).fill("500")
    category.fill("пшеничная мука")
    category.press("Enter")
    expect(category).to_have_value("Мука")
    expect(supplier_row(page, "Поставщик А")).to_be_visible()
    category.fill("Нет такой категории")
    expect(form.get_by_text("Ничего не найдено.")).to_be_visible()
    category.press("Escape")
    expect(category).to_have_value("Мука")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")


def test_slow_catalog_search_keeps_reopened_category_focused(page: Page, demo_data: dict):
    page.goto("/")
    category = page.get_by_role("combobox", name="Категория товара")
    category.fill("Сахар")
    sugar = demo_data["categories"]["sugar"]["id"]
    with page.expect_response(lambda r: "/api/suppliers?" in r.url and sugar in r.url):
        page.get_by_role("option", name="Сахар", exact=True).click()
    held = []
    page.route("**/api/suppliers?*", lambda route: held.append(route))
    with page.expect_request("**/api/suppliers?*"):
        page.get_by_label("Количество", exact=True).fill("500")
    category.click()
    expect(page.get_by_role("option", name="Мука", exact=True)).to_be_visible()
    assert len(held) == 1
    with page.expect_response("**/api/suppliers?*"):
        held[0].continue_()
    expect(page.locator(".supplierRow").first).to_be_visible()
    expect(category).to_be_focused()
    expect(page.get_by_role("option", name="Мука", exact=True)).to_be_visible()
