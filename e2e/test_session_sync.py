"""Shared cookies, client session notifications, and community drafts in Chromium."""

import re
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, expect

from e2e.stand import Stand
from e2e.ui import open_selection, search, select_offer, selection_count, sign_in, sign_out


def rotate_shared_cookie(page: Page, stand: Stand, username: str):
    request = page.context.request
    endpoint = f"{stand.base_url}/api/session"
    current = request.get(endpoint).json()
    renewed = request.post(endpoint, headers={"X-CSRF-Token": current["csrf_token"]},
                           data={"username": username, "password": stand.passwords[username]})
    assert renewed.ok
    assert renewed.json()["csrf_token"] != current["csrf_token"]


def test_p1_logout_and_login_update_another_tabs_private_selection(page: Page, stand: Stand, demo_data: dict):
    a = demo_data["suppliers"]["a"]["name"]
    flour = demo_data["products"]["a_flour"]["name"]
    page.goto("/")
    sign_in(page, stand, "anna")
    search(page, "Мука")
    select_offer(page, a, flour, warehouse=demo_data["offers"]["a_east"]["warehouse"])
    open_selection(page)
    selection_count(page, 1)
    item = page.get_by_role("group", name=a, exact=True)
    expect(item).to_be_visible()

    other_tab = page.context.new_page()
    other_tab.goto("/")
    expect(other_tab.get_by_role("button", name="Выйти", exact=True)).to_be_visible()
    sign_out(other_tab)
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    selection_count(page, 0)
    expect(item).to_have_count(0)

    sign_in(other_tab, stand, "boris")
    banner = page.get_by_role("banner")
    expect(banner.get_by_text(demo_data["buyers"]["boris"]["display_name"], exact=True)).to_be_visible()
    expect(banner.get_by_text(demo_data["buyers"]["anna"]["display_name"], exact=True)).to_have_count(0)
    open_selection(page)
    expect(page.get_by_role("heading", name="Пока нет выбранных компаний")).to_be_visible()
    selection_count(page, 0)


@pytest.mark.parametrize("change", ["notification", "csrf_failure"])
def test_p1_candidate_draft_is_cleared_on_direct_buyer_change(page: Page, stand: Stand, demo_data: dict, change: str):
    page.goto("/candidates/new")
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, "anna")
    form_name = page.get_by_role("textbox", name="Название поставщика", exact=True)
    category = page.get_by_role("combobox", name="Категория товара", exact=True)
    expect(category.locator("option", has_text="Мука")).to_be_attached()
    category.select_option(label="Мука")
    form_name.fill("Черновик первого закупщика")
    page.get_by_role("textbox", name=re.compile("^Контакт для связи")).fill("Внутренний контакт")
    page.get_by_text("Условия доставки", exact=False).click()
    page.get_by_role("textbox", name="Откуда отгружают").fill("Склад первого закупщика")

    if change == "notification":
        other_tab = page.context.new_page()
        other_tab.goto("/login")
        expect(other_tab.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
        sign_in(other_tab, stand, "boris")
    else:
        # Exercise the CSRF recovery path when this page has not received a notification.
        rotate_shared_cookie(page, stand, "boris")
        with page.expect_response(lambda response: urlsplit(response.url).path == "/api/candidates") as attempt:
            page.get_by_role("button", name="Добавить в подборку", exact=True).click()
        assert attempt.value.status == 403
    expect(page.get_by_role("banner").get_by_text(demo_data["buyers"]["boris"]["display_name"], exact=True)).to_be_visible()
    expect(page).to_have_url(re.compile(r"/candidates/new/?$"))
    expect(form_name).to_have_value("")
    expect(category).to_have_value("")
    expect(page.get_by_role("textbox", name=re.compile("^Контакт для связи"))).to_have_value("")
    page.get_by_text("Условия доставки", exact=False).click()
    expect(page.get_by_role("textbox", name="Откуда отгружают")).to_have_value("")

    page.get_by_role("button", name="Добавить в подборку", exact=True).click()
    expect(form_name).to_have_accessible_description("Введите название поставщика.")
    open_selection(page)
    expect(page.get_by_role("heading", name="Пока нет выбранных компаний")).to_be_visible()


def test_p2_candidate_retry_keeps_key_after_same_buyer_rotates_csrf(page: Page, stand: Stand):
    page.goto("/candidates/new")
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, "anna")
    name = "Кандидат с потерянным ответом"
    draft = page.get_by_role("textbox", name="Название поставщика", exact=True)
    draft.fill(name)
    category = page.get_by_role("combobox", name="Категория товара", exact=True)
    expect(category.locator("option", has_text="Мука")).to_be_attached()
    category.select_option(label="Мука")

    keys, statuses = [], []

    def interrupt_first(route):
        keys.append(route.request.headers["idempotency-key"])
        response = route.fetch()
        statuses.append(response.status)
        if len(statuses) == 1:
            route.abort()
        else:
            route.fulfill(response=response)

    page.route("**/api/candidates", interrupt_first)
    submit = page.get_by_role("button", name="Добавить в подборку", exact=True)
    submit.click()
    expect(page.get_by_role("alert")).to_contain_text("Не удалось добавить кандидата")
    assert statuses == [201]
    expect(draft).to_have_value(name)

    # Rotate the actual cookie without notifying this page, so its next request carries stale CSRF.
    rotate_shared_cookie(page, stand, "anna")

    submit.click()
    expect(page.get_by_role("alert")).to_contain_text("Не удалось подтвердить сеанс")
    expect(submit).to_be_enabled()
    expect(draft).to_have_value(name)
    submit.click()
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
    assert statuses == [201, 403, 200]
    assert len(set(keys)) == 1
    selection_count(page, 1)


def test_p5_guest_comment_survives_csrf_refresh_and_clears_on_login(page: Page, stand: Stand, demo_data: dict):
    supplier = demo_data["suppliers"]["a"]["id"]
    path = f"/api/suppliers/{supplier}/comments"
    with page.expect_response(lambda response: urlsplit(response.url).path == "/api/session"):
        page.goto(f"/suppliers/{supplier}#supplier-comments")
    comments = page.get_by_role("region", name="Комментарии к поставщику")
    draft = comments.get_by_role("textbox", name="Публичный комментарий")
    note = "Заметка при обновлении гостевого сеанса"
    draft.fill(note)
    page.context.clear_cookies(name="goulash_session")

    keys, statuses = [], []

    def capture(response):
        if urlsplit(response.url).path == path and response.request.method == "POST":
            keys.append(response.request.headers["idempotency-key"])
            statuses.append(response.status)

    page.on("response", capture)
    submit = comments.get_by_role("button", name="Добавить комментарий", exact=True)
    submit.click()
    expect(comments.get_by_role("alert")).to_contain_text("Не удалось подтвердить сеанс")
    expect(draft).to_have_value(note)
    submit.click()
    expect(comments.get_by_text(note, exact=True)).to_have_count(1)
    assert statuses == [403, 201]
    assert len(set(keys)) == 1

    draft.fill("Этот гостевой черновик должен исчезнуть")
    other_tab = page.context.new_page()
    other_tab.goto("/")
    sign_in(other_tab, stand, "anna")
    expect(draft).to_have_value("")
    expect(comments.get_by_text(note, exact=True)).to_have_count(1)
