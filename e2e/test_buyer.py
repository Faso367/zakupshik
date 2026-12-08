"""T01 purchase and buyer workflows on the built app through its public UI."""

import re
from contextlib import contextmanager
from urllib.parse import urlsplit

import sqlalchemy as sa
from playwright.sync_api import Locator, Page, Response, Route, expect

from e2e.stand import Stand
from e2e.ui import (
    offer_button,
    open_selection,
    open_supplier,
    search,
    select_offer,
    selection_count,
    sign_in,
    sign_out,
    supplier_row,
)


def test_e01_flour_order_to_contact(page: Page, demo_data: dict):
    a = demo_data["suppliers"]["a"]
    b = demo_data["suppliers"]["b"]
    source_url = a["source_url"]

    page.goto("/")
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    expect(page).to_have_url(re.compile(r"[?&]quantity=500(?:&|$)"))
    row = supplier_row(page, a["name"])
    expect(row.get_by_text(re.compile(r"Мин\. партия\s*·\s*500\s*кг"))).to_be_visible()
    expect(row.get_by_text("Екатеринбург", exact=False)).to_be_visible()
    contact = demo_data["contact_a"]
    expect(row.get_by_role("link", name=contact["value"])).to_have_attribute("href", contact["href"])
    no_contact = supplier_row(page, b["name"])
    expect(no_contact.get_by_text("Телефон и почта не указаны.")).to_be_visible()
    expect(no_contact.get_by_role("link", name="Страница в источнике")).to_have_attribute("href", b["source_url"])

    open_supplier(page, a["name"])
    expect(page).to_have_url(re.compile(rf"/suppliers/{a['id']}(?:[?#]|$)"))
    east = page.get_by_role("region", name="Восточный", exact=True)
    expect(east.get_by_text(re.compile(r"500\s*кг")).first).to_be_visible()
    expect(east.get_by_text("Екатеринбург", exact=False).first).to_be_visible()
    expect(page.get_by_role("link", name=re.compile(re.escape(contact["value"]))).first).to_have_attribute(
        "href", contact["href"],
    )

    # The fixture source uses a reserved .example host.
    page.context.route(source_url, lambda route: route.fulfill(body="Контрольный источник А"))
    with page.expect_popup() as popup:
        page.get_by_role("link", name="Источник поставщика", exact=True).click()
    expect(popup.value).to_have_url(source_url)
    popup.value.close()


@contextmanager
def unavailable_catalog(stand: Stand):
    engine = sa.create_engine(stand.database_url)
    try:
        with engine.begin() as db:
            db.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            db.exec_driver_sql("ALTER TABLE public.offers RENAME TO e02_unavailable_offers")
        try:
            yield
        finally:
            with engine.begin() as db:
                db.exec_driver_sql("ALTER TABLE public.e02_unavailable_offers RENAME TO offers")
    finally:
        engine.dispose()


def test_e02_empty_catalog_and_retry_after_real_503(page: Page, stand: Stand, demo_data: dict):
    page.goto("/")
    search(page, "Упаковка")
    empty = page.get_by_role("heading", name="Совпадений нет")
    expect(empty).to_be_visible()
    expect(page.get_by_text("Попробуйте другую категорию", exact=False)).to_be_visible()

    def catalog_response(response):
        return urlsplit(response.url).path == "/api/suppliers"

    with unavailable_catalog(stand):
        with page.expect_response(catalog_response, timeout=10000) as failed:
            search(page, "Мука", territory="Екатеринбург")
        assert failed.value.status == 503
        error = failed.value.json()["error"]
        assert error["code"] == "catalog_unavailable"
        expect(page.get_by_role("alert").filter(has_text=error["message"])).to_be_visible()
        expect(empty).to_be_hidden()

    with page.expect_response(catalog_response) as recovered:
        page.get_by_role("button", name="Повторить поиск").click()
    assert recovered.value.status == 200
    expect(supplier_row(page, demo_data["suppliers"]["a"]["name"])).to_be_visible()
    expect(supplier_row(page, demo_data["suppliers"]["b"]["name"])).to_be_visible()


def selection_group(page: Page, name: str) -> Locator:
    return page.get_by_role("group", name=name, exact=True)


def catalog_filter(page: Page, *, name: str = "Фильтры подборки") -> Locator:
    toggle = page.get_by_role("button", name=re.compile(r"^Фильтры(?:\b|\s|$)"))
    expect(toggle).to_be_visible()
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    return page.get_by_role("complementary", name=name, exact=True)


def test_e03_two_products_filter_compare_and_remove(page: Page, stand: Stand, demo_data: dict):
    a, b = [demo_data["suppliers"][key]["name"] for key in ("a", "b")]
    flour, sugar = [demo_data["products"][key]["name"] for key in ("a_flour", "a_sugar")]
    east = demo_data["offers"]["a_east"]["warehouse"]
    page.goto("/")
    sign_in(page, stand, "anna")

    search(page, "Мука", territory="Екатеринбург", quantity=500)
    select_offer(page, a, flour, warehouse=east)
    selection_count(page, 1)
    search(page, "Сахар", territory="Екатеринбург", quantity=500)
    select_offer(page, a, sugar)
    selection_count(page, 1)
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    select_offer(page, b, flour)
    selection_count(page, 2)

    open_selection(page)
    group_a = selection_group(page, a)
    contact = demo_data["contact_a"]
    expect(group_a.get_by_role("article")).to_have_count(2)
    for row in group_a.get_by_role("article").all():
        expect(row.get_by_role("link", name=contact["value"])).to_have_attribute("href", contact["href"])
    expect(group_a.get_by_text(sugar, exact=True)).to_be_visible()
    filters = catalog_filter(page)
    filters.get_by_role("combobox", name="Категория товара", exact=True).select_option(label="Мука")
    filters.get_by_role("button", name="Применить фильтры").click()
    expect(group_a.get_by_text(sugar, exact=True)).to_be_hidden()
    selection_count(page, 2)

    page.get_by_role("link", name="Сравнить", exact=True).click()
    table = page.get_by_role("table")
    expect(table.get_by_role("columnheader", name=a, exact=False)).to_be_visible()
    expect(table.get_by_role("columnheader", name=b, exact=False)).to_be_visible()
    expect(table.get_by_text(sugar, exact=False)).to_have_count(0)

    page.get_by_role("link", name="В подборку", exact=True).click()
    catalog_filter(page).get_by_role("button", name="Сбросить", exact=True).click()
    offer_button(group_a, a, sugar, selected=True).click()
    expect(group_a.get_by_text(sugar, exact=True)).to_be_hidden()
    page.reload()
    expect(offer_button(group_a, a, flour, warehouse=east, selected=True)).to_be_visible()
    expect(offer_button(selection_group(page, b), b, flour, selected=True)).to_be_visible()
    expect(group_a.get_by_text(sugar, exact=True)).to_be_hidden()
    selection_count(page, 2)


def test_e03_two_warehouses_of_one_product(page: Page, stand: Stand, demo_data: dict):
    a = demo_data["suppliers"]["a"]["name"]
    flour = demo_data["products"]["a_flour"]["name"]
    east, west = [demo_data["offers"][key]["warehouse"] for key in ("a_east", "a_west")]
    page.goto("/")
    sign_in(page, stand, "anna")
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    open_supplier(page, a)

    select_offer(page, a, flour, warehouse=east)
    select_offer(page, a, flour, warehouse=west)
    selection_count(page, 1)
    open_selection(page)
    group_a = selection_group(page, a)
    expect(offer_button(group_a, a, flour, warehouse=east, selected=True)).to_be_visible()
    expect(offer_button(group_a, a, flour, warehouse=west, selected=True)).to_be_visible()
    expect(page.get_by_role("button", name="Сравнить", exact=True)).to_be_disabled()
    offer_button(group_a, a, flour, warehouse=east, selected=True).click()
    expect(group_a.get_by_text(east, exact=False)).to_have_count(0)

    page.reload()
    expect(offer_button(group_a, a, flour, warehouse=west, selected=True)).to_be_visible()
    expect(group_a.get_by_text(east, exact=False)).to_have_count(0)
    selection_count(page, 1)


def test_e04_filtered_selection_loses_comparison(page: Page, stand: Stand, demo_data: dict):
    a, b, c = [demo_data["suppliers"][key]["name"] for key in ("a", "b", "c")]
    flour = demo_data["products"]["a_flour"]["name"]
    east = demo_data["offers"]["a_east"]["warehouse"]
    page.goto("/")
    sign_in(page, stand, "anna")
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    select_offer(page, a, flour, warehouse=east)
    select_offer(page, b, flour)
    search(page, "Мука", territory="Челябинск")
    select_offer(page, c, flour)
    selection_count(page, 3)

    open_selection(page)
    filters = catalog_filter(page)
    filters.get_by_role("combobox", name="Статус общения", exact=True).select_option(label="На связи")
    filters.get_by_role("button", name="Применить фильтры").click()
    expect(selection_group(page, a)).to_be_visible()
    expect(selection_group(page, b)).to_be_hidden()
    expect(selection_group(page, c)).to_be_visible()
    expect(page.get_by_role("link", name="Сравнить", exact=True)).to_be_visible()
    selection_count(page, 3)

    offer_button(selection_group(page, c), c, flour, selected=True).click()
    expect(selection_group(page, c)).to_be_hidden()
    expect(page.get_by_role("button", name="Сравнить", exact=True)).to_be_disabled()
    selection_count(page, 2)
    catalog_filter(page).get_by_role("button", name="Сбросить", exact=True).click()
    expect(selection_group(page, a)).to_be_visible()
    expect(selection_group(page, b)).to_be_visible()
    expect(selection_group(page, c)).to_be_hidden()
    selection_count(page, 2)


def test_e05_guest_return_and_isolated_buyer_selections(page: Page, new_context, stand: Stand, demo_data: dict):
    a = demo_data["suppliers"]["a"]["name"]
    b = demo_data["suppliers"]["b"]["name"]
    flour = demo_data["products"]["a_flour"]["name"]
    east = demo_data["offers"]["a_east"]["warehouse"]
    page.goto("/")
    open_selection(page)
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    expect(page.get_by_role("textbox", name="Логин", exact=True)).to_have_accessible_description(re.compile("Латинские буквы"))
    expect(page.get_by_label("Пароль", exact=True)).to_have_accessible_description(re.compile("выданный пароль"))
    sign_in(page, stand, "anna")
    expect(page.get_by_role("heading", name=re.compile(r"^Подборка"))).to_be_visible()

    page.get_by_role("link", name="В выдачу", exact=True).click()
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    select_offer(page, a, flour, warehouse=east)
    open_selection(page)
    expect(selection_group(page, a)).to_be_visible()

    sign_out(page)
    sign_in(page, stand, "boris")
    expect(page.get_by_role("heading", name="Пока нет выбранных компаний")).to_be_visible()
    selection_count(page, 0)
    page.get_by_role("link", name="В выдачу", exact=True).click()
    search(page, "Мука", territory="Екатеринбург", quantity=500)
    select_offer(page, b, flour)
    open_selection(page)
    expect(selection_group(page, b)).to_be_visible()
    expect(selection_group(page, a)).to_be_hidden()
    selection_count(page, 1)

    anna = new_context().new_page()
    anna.goto("/selection")
    expect(anna.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(anna, stand, "anna")
    expect(offer_button(selection_group(anna, a), a, flour, warehouse=east, selected=True)).to_be_visible()
    expect(selection_group(anna, b)).to_be_hidden()
    selection_count(anna, 1)


def contact_status(scope: Locator, company: str, product: str) -> Locator:
    return scope.get_by_role("combobox", name=f"Статус общения: {company}, {product}", exact=True)


def test_e06_private_contact_statuses(page: Page, new_context, stand: Stand, demo_data: dict):
    a = demo_data["suppliers"]["a"]["name"]
    flour, sugar = [demo_data["products"][key]["name"] for key in ("a_flour", "a_sugar")]
    east = demo_data["offers"]["a_east"]["warehouse"]
    anna = page
    boris = new_context().new_page()
    profiles = {"anna": anna, "boris": boris}

    def fields(browser_page: Page):
        return {
            "a_flour": contact_status(browser_page.get_by_role("region", name=east, exact=True), a, flour),
            "a_sugar": contact_status(browser_page.get_by_role("region", name=sugar, exact=True), a, sugar),
        }

    for username, browser_page in profiles.items():
        browser_page.goto("/")
        sign_in(browser_page, stand, username)
        search(browser_page, "Мука", territory="Екатеринбург")
        open_supplier(browser_page, a)
        for key, field in fields(browser_page).items():
            expected = demo_data["contact_statuses"][username][key]
            expect(field).to_have_value(expected)
            field.select_option("ready")
            expect(field).to_have_value("ready")
            field.select_option(expected)
        for key, field in fields(browser_page).items():
            expect(field).to_have_value(demo_data["contact_statuses"][username][key])
        select_offer(browser_page, a, flour, warehouse=east)
        select_offer(browser_page, a, sugar)
        open_selection(browser_page)
        filters = catalog_filter(browser_page)
        filters.get_by_role("combobox", name="Статус общения", exact=True).select_option("in_contact")
        filters.get_by_role("button", name="Применить фильтры").click()
        match = offer_button(selection_group(browser_page, a), a, flour, warehouse=east, selected=True)
        if username == "anna":
            expect(match).to_be_visible()
            expect(selection_group(browser_page, a).get_by_text(sugar, exact=True)).to_be_hidden()
        else:
            expect(browser_page.get_by_role("heading", name="Совпадений нет")).to_be_visible()
        browser_page.get_by_role("link", name=re.compile(r"^Goulash, к поиску$", re.I)).click()
        search(browser_page, "Мука", territory="Екатеринбург")
        open_supplier(browser_page, a)
        for key, field in fields(browser_page).items():
            expect(field).to_have_value(demo_data["contact_statuses"][username][key])


def test_e06_idempotent_public_note(page: Page, new_context, stand: Stand, demo_data: dict):
    a, b = [demo_data["suppliers"][key]["name"] for key in ("a", "b")]
    a_id = demo_data["suppliers"]["a"]["id"]
    guest = page
    guest.goto("/")
    search(guest, "Мука", territory="Екатеринбург")
    open_supplier(guest, b)
    b_comments = re.compile(r"^Комментарии\s*0$")
    expect(guest.get_by_role("heading", name=b_comments)).to_be_visible()
    guest.go_back()
    open_supplier(guest, a)

    note = "Для заказа 500 кг запросить стоимость второго рейса."
    keys, statuses = [], []

    def lose_first_post_response(route: Route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        keys.append(route.request.headers["idempotency-key"])
        response = route.fetch()
        statuses.append(response.status)
        if len(statuses) == 1:
            route.abort()
        else:
            route.fulfill(response=response)

    comments_path = f"**/api/suppliers/{a_id}/comments"
    guest.route(comments_path, lose_first_post_response)
    section = guest.get_by_role("region", name="Комментарии к поставщику")
    draft = section.get_by_role("textbox", name="Публичный комментарий")
    submit = section.get_by_role("button", name="Добавить комментарий")
    draft.fill(note)
    submit.click()
    expect(section.get_by_role("alert")).to_be_visible()
    expect(draft).to_have_value(note)
    submit.click()
    expect(section.get_by_text(note, exact=True)).to_have_count(1)
    assert statuses == [201, 200]
    assert len(keys) == 2 and keys[0] == keys[1]
    guest.unroute(comments_path, lose_first_post_response)

    for username in ("anna", "boris"):
        buyer = new_context().new_page()
        buyer.goto("/")
        sign_in(buyer, stand, username)
        search(buyer, "Мука", territory="Екатеринбург")
        open_supplier(buyer, a)
        comments = buyer.get_by_role("region", name="Комментарии к поставщику")
        expect(comments.get_by_text(note, exact=True)).to_have_count(1)
        expect(comments.get_by_text(demo_data["comment"]["text"], exact=True)).to_be_visible()

    guest.get_by_role("link", name=re.compile(r"^Goulash, к поиску$", re.I)).click()
    search(guest, "Мука", territory="Екатеринбург")
    open_supplier(guest, b)
    expect(guest.get_by_role("heading", name=b_comments)).to_be_visible()


def test_e07_public_category_and_candidate_with_manual_zone(page: Page, new_context, stand: Stand):
    category = "Ржаные смеси"
    candidate = "Пекарный резерв"
    city = "Екатеринбург"

    page.goto("/")
    sign_in(page, stand, "anna")
    page.get_by_role("button", name="Добавить категорию", exact=True).click()
    dialog = page.get_by_role("dialog", name="Добавить категорию", exact=True)
    dialog.get_by_role("textbox", name="Название категории").fill(category)
    def category_post(response: Response) -> bool:
        return response.request.method == "POST" and urlsplit(response.url).path == "/api/categories"

    with page.expect_response(category_post) as created:
        dialog.get_by_role("button", name="Добавить", exact=True).click()
    assert created.value.status == 201
    expect(dialog).to_be_hidden(timeout=15000)
    expect(page.get_by_role("spinbutton", name="Количество")).to_have_value("1")
    expect(page.get_by_role("combobox", name="Город или регион доставки")).to_have_value("ekaterinburg")
    expect(page).to_have_url(re.compile(r"[?&]quantity_unit=kg(?:&|$)"))

    boris = new_context().new_page()
    boris.goto("/")
    sign_in(boris, stand, "boris")
    boris.get_by_role("link", name="Добавить кандидата", exact=True).click()
    boris.get_by_role("textbox", name="Название поставщика", exact=True).fill(candidate)
    boris.get_by_role("combobox", name="Категория товара", exact=True).select_option(label=category)
    boris.get_by_text("Условия доставки", exact=False).click()
    boris.get_by_role("combobox", name="Куда доставляют").select_option(label=city)
    boris.get_by_role("combobox", name="Способ доставки").select_option("supplier")
    boris.get_by_role("button", name="Добавить в подборку", exact=True).click()
    expect(boris.get_by_role("heading", name=candidate, exact=True)).to_be_visible()
    open_selection(boris)
    expect(selection_group(boris, candidate)).to_be_visible()
    selection_count(boris, 1)

    guest = new_context().new_page()
    guest.goto("/")
    categories = guest.get_by_role("combobox", name="Категория товара", exact=True)
    categories.click()
    expect(guest.get_by_role("option", name=f"{category} · Анна", exact=True)).to_be_visible()
    search(guest, category)
    row = supplier_row(guest, candidate)
    expect(row.get_by_text("Не проверен", exact=True)).to_be_visible()
    expect(row.get_by_text("Добавил(а) Борис", exact=True)).to_be_visible()
    expect(row.get_by_text("Доставка со слов закупщика", exact=True)).to_be_visible()

    filters = catalog_filter(guest, name="Фильтры поставщиков")
    filters.get_by_role("combobox", name="Условия доставки", exact=True).select_option("confirmed")
    filters.get_by_role("button", name="Применить фильтры").click()
    expect(guest.get_by_role("heading", name="Совпадений нет")).to_be_visible()
    expect(row).to_have_count(0)
