"""FZ02 on the private PostgreSQL stand with the real purchase API."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from goulash.infrastructure.postgres.catalog_models import Category

from .stand import Stand
from .ui import sign_in, sign_out


@pytest.fixture(autouse=True)
def egg_category(stand: Stand):
    engine = create_engine(stand.database_url)
    try:
        with Session(engine) as session, session.begin():
            session.add(Category(name="Яйца", normalized_name="яйца"))
    finally:
        engine.dispose()


def create_order(page: Page) -> str:
    page.get_by_role("button", name="Новый заказ", exact=True).click()
    expect(page).to_have_url(re.compile(r"/orders/[0-9a-f-]{36}$"))
    expect(page.get_by_role("heading", name="Позиции заказа")).to_be_visible()
    return urlsplit(page.url).path


def choose(row: Locator, name: str, query: str, result: str, *, keyboard: bool = False):
    field = row.get_by_role("combobox", name=name, exact=True)
    field.fill(query)
    option = row.get_by_role("option", name=result, exact=True)
    expect(option).to_be_visible()
    if keyboard:
        field.press("ArrowDown")
        expect(option).to_have_attribute("aria-selected", "true")
        field.press("Enter")
    else:
        option.click()
    expect(field).to_have_attribute("aria-expanded", "false")


@pytest.mark.parametrize(("username", "width"), [("anna", 320), ("boris", 1280)])
def test_fz02_edits_and_reopens_order(page: Page, stand: Stand, username: str, width: int):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    page.get_by_role("navigation", name="Закупки").get_by_role("link", name="Заказы", exact=True).click()
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["returnTo"] == ["/orders"]

    sign_in(page, stand, username)
    expect(page).to_have_url(re.compile(r"/orders$"))
    expect(page.get_by_role("link", name="Заказы", exact=True)).to_have_attribute("aria-current", "page")
    expect(page.get_by_text("Пока нет заказов.")).to_be_visible()
    order_path = create_order(page)

    territory = page.get_by_label("Город или регион доставки", exact=True)
    expect(territory.locator('option[value="ekaterinburg"]')).to_be_attached()
    territory.select_option(label="Екатеринбург")
    address = page.get_by_label("Адрес доставки", exact=True)
    address.fill("ул. Примерная, 1")
    page.get_by_label("Нужно к", exact=True).fill("2026-12-10")

    add = page.get_by_role("button", name="Добавить товар", exact=True)
    data = [
        ("пшеничная мука", "Мука Категория", "Мука", "100,5", "кг", "Килограмм", False),
        ("сахар-песок", "Сахар-песок Товар · Сахар · Поставщик А", "Сахар-песок", "50", "кг", "Килограмм", True),
        ("яйца", "Яйца Категория", "Яйца", "500", "шт.", "Штука", True),
    ]
    for index, (query, option, product, quantity, unit, unit_label, keyboard) in enumerate(data, 1):
        row = page.get_by_role("row", name=f"Позиция {index}", exact=True)
        name = row.get_by_role("combobox", name="Товар", exact=True)
        if index > 1:
            add.press("Enter")
            expect(name).to_be_focused()
        choose(row, "Товар", query, option, keyboard=keyboard)
        expect(name).to_have_value(product)
        row.get_by_label("Количество", exact=True).fill(quantity)
        choose(row, "Единица", unit, unit_label)
        expect(row.get_by_label("Количество", exact=True)).to_have_value(quantity)

    flour = page.get_by_role("row", name="Позиция 1", exact=True)
    quantity = flour.get_by_label("Количество", exact=True)
    choose(flour, "Единица", "поддон", "Палета")
    expect(flour.get_by_text("Для этой единицы нужно целое количество.")).to_be_visible()
    expect(quantity).to_have_attribute("aria-invalid", "true")
    choose(flour, "Единица", "кг", "Килограмм")
    expect(flour.get_by_text("Для этой единицы нужно целое количество.")).to_have_count(0)
    product = flour.get_by_role("combobox", name="Товар", exact=True)
    product.focus()
    expect(flour.get_by_role("option", name="Мука Категория", exact=True)).to_be_visible()
    product.press("Escape")
    expect(product).to_have_attribute("aria-expanded", "false")

    product.fill("мука пшеничная")
    flour_a = flour.get_by_role("option", name="Мука пшеничная Товар · Мука · Поставщик А", exact=True)
    flour_b = flour.get_by_role("option", name="Мука пшеничная Товар · Мука · Поставщик Б", exact=True)
    expect(flour_a).to_be_visible()
    expect(flour_b).to_be_visible()
    supplier_product = "b_flour" if username == "anna" else "a_flour"
    (flour_b if username == "anna" else flour_a).click()
    expect(product).to_have_value("Мука пшеничная")

    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_text("Черновик сохранён.")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") == width
    order_id = order_path.rsplit("/", 1)[-1]
    saved = page.request.get(f"/api/me/purchase-orders/{order_id}")
    assert saved.ok
    saved_items = saved.json()["items"]
    expected_flour_id = stand.data["products"][supplier_product]["id"]
    assert saved_items[0]["product_id"] == expected_flour_id
    assert saved_items[1]["product_id"] == stand.data["products"]["a_sugar"]["id"]
    assert saved_items[2]["product_id"] is None
    page.get_by_role("link", name="К заказам", exact=True).click()
    expect(page.get_by_text(re.compile("Позиций: 3"))).to_be_visible()
    page.locator(f'a[href="{order_path}"]').click()

    sign_out(page)
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, username)
    expect(page).to_have_url(re.compile(re.escape(order_path) + r"$"))
    expect(address).to_have_value("ул. Примерная, 1")
    expect(product).to_have_value("Мука пшеничная")
    expect(quantity).to_have_value("100.5")
    expect(page.get_by_label("Нужно к", exact=True)).to_have_value("2026-12-10")
    sugar = page.get_by_role("row", name="Позиция 2", exact=True)
    expect(sugar.get_by_role("combobox", name="Товар", exact=True)).to_have_value("Сахар-песок")

    page.get_by_role("button", name="Убрать позицию 2", exact=True).click()
    eggs = page.get_by_role("row", name="Позиция 2", exact=True).get_by_role("combobox", name="Товар", exact=True)
    expect(eggs).to_be_focused()
    expect(eggs).to_have_value("Яйца")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_text("Черновик сохранён.")).to_be_visible()
    page.reload()
    expect(eggs).to_have_value("Яйца")
    expect(page.get_by_role("row", name="Позиция 3", exact=True)).to_have_count(0)
    updated = page.request.get(f"/api/me/purchase-orders/{order_id}")
    assert updated.ok
    updated_items = updated.json()["items"]
    assert [row["id"] for row in updated_items] == [saved_items[0]["id"], saved_items[2]["id"]]
    assert updated_items[0]["product_id"] == expected_flour_id


def test_fz02_keeps_orders_private_on_direct_links_and_profile_change(page: Page, stand: Stand, browser: Browser):
    page.goto("/orders")
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, "anna")
    anna_order = create_order(page)
    address = page.get_by_label("Адрес доставки", exact=True)
    address.fill("Адрес тестового заказа Анны")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_text("Черновик сохранён.")).to_be_visible()
    address.fill("Несохранённый адрес Анны")

    isolated = browser.new_context(base_url=stand.base_url)
    try:
        second = isolated.new_page()
        second.goto(anna_order)
        expect(second.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
        assert parse_qs(urlsplit(second.url).query)["returnTo"] == [anna_order]
        sign_in(second, stand, "boris")
        expect(second.get_by_text("Заказ не найден или недоступен.")).to_be_visible()
        second.get_by_role("link", name="К заказам", exact=True).click()
        expect(second.get_by_text("Пока нет заказов.")).to_be_visible()
        boris_order = create_order(second)
        page.goto(boris_order)
        expect(page.get_by_text("Заказ не найден или недоступен.")).to_be_visible()
        page.goto(anna_order)
        expect(address).to_have_value("Адрес тестового заказа Анны")

        other_tab = page.context.new_page()
        other_tab.goto(stand.base_url)
        sign_out(other_tab)
        expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
        expect(address).to_have_count(0)
        sign_in(other_tab, stand, "boris")
        page.goto(anna_order)
        expect(page.get_by_text("Заказ не найден или недоступен.")).to_be_visible()
        expect(address).to_have_count(0)
        page.goto(boris_order)
        expect(address).to_have_value("")
    finally:
        isolated.close()


def test_fz02_keeps_input_when_revision_conflicts(page: Page, stand: Stand):
    page.goto("/orders")
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, "anna")
    order_path = create_order(page)
    another = page.context.new_page()
    another.goto(stand.base_url + order_path)
    address = page.get_by_label("Адрес доставки", exact=True)
    address.fill("Изменения в первой вкладке")
    another.get_by_label("Адрес доставки", exact=True).fill("Актуальный адрес")
    another.get_by_role("button", name="Сохранить", exact=True).click()
    expect(another.get_by_text("Черновик сохранён.")).to_be_visible()

    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("alert", name="")).to_contain_text("Заказ изменился.")
    expect(address).to_have_value("Изменения в первой вкладке")
    page.get_by_role("button", name="Открыть актуальную версию", exact=True).click()
    expect(address).to_have_value("Актуальный адрес")


def test_fz02_retries_creation_with_the_same_key_after_lost_reply(page: Page, stand: Stand):
    page.goto("/")
    page.get_by_role("link", name="Заказы", exact=True).click()
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, "anna")
    expect(page.get_by_text("Пока нет заказов.")).to_be_visible()
    created = []

    def drop_after_save(route: Route):
        response = route.fetch()
        assert response.status == 201
        created.append(response.json()["id"])
        route.abort()

    page.route(re.compile(r"/api/me/purchase-orders$"), drop_after_save, times=1)
    page.get_by_role("button", name="Новый заказ", exact=True).click()
    expect(page.get_by_role("alert")).to_have_text("Не удалось подтвердить создание заказа. Повторите попытку.")
    assert create_order(page) == f"/orders/{created[0]}"
    page.get_by_role("link", name="К заказам", exact=True).click()
    expect(page.locator("main li")).to_have_count(1)
