"""T02 on the built Nuxt UI, private FastAPI/PostgreSQL and the real worker."""

import json
import re
from datetime import datetime
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, expect

from goulash.management.merge import main as operator
from goulash.worker import main as collection

from e2e.stand import Stand
from e2e.ui import open_selection, open_supplier, search, selection_count, sign_in, supplier_row
from e2e.worker_fixture import (
    DIRECTORY, DOCUMENTS, DUPLICATE, FLOUR, HOME, INN, KNOWN_NAME, NEW, NEW_NAME, OBSERVED, OLD, OLD_NAME, SUGAR,
    ControlledSource, WorkerStand, archived_profile, directory_page, documents_page, home_page, profile_page,
)


@pytest.fixture
def worker_source(stand: Stand, monkeypatch):
    with ControlledSource().serve(monkeypatch) as source:
        running = WorkerStand(stand.database_url, monkeypatch)
        try:
            yield running, source
        finally:
            running.close()


def card(page: Page, company_id, name: str):
    path = f"/suppliers/{company_id}"
    with page.expect_response(lambda response: urlsplit(response.url).path == f"/api{path}") as received:
        page.goto(path)
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
    assert received.value.ok
    return received.value.json()


def offer_minimum(page: Page, minimum: int):
    offer = page.get_by_role("region", name=FLOUR, exact=True)
    value = offer.get_by_text("Мин. партия", exact=True).locator("..").locator("dd")
    expect(value).to_have_text(re.compile(rf"^{minimum}\s*кг(?:\s|$)"))


def results(panel):
    disclosure = panel.get_by_text("Результаты по источникам и условиям", exact=True)
    details = disclosure.locator("..")
    if details.get_attribute("open") is None:
        disclosure.click()
    return details


def confirmed_at(result, label: str, url: str) -> datetime:
    section = result.get_by_role("listitem").filter(has=result.page.get_by_text(label, exact=True)).filter(
        has=result.page.get_by_role("link", name=url, exact=True),
    )
    date = section.get_by_text("Дата подтверждения", exact=False).locator("time")
    expect(date).to_be_visible()
    return datetime.fromisoformat(date.get_attribute("datetime"))


def test_e08_manual_refresh_partial_failure_recovers(
    page: Page, demo_data: dict, worker_source,
):
    running, source = worker_source
    catalog = running.seed(demo_data)
    source.page(HOME, home_page(450))
    source.page(DOCUMENTS, status=404)
    neighbor = demo_data["suppliers"]["b"]
    before_neighbor = card(page, neighbor["id"], neighbor["name"])
    card(page, catalog.known_id, KNOWN_NAME)
    offer_minimum(page, 500)

    panel = page.get_by_role("region", name="Обновление карточки", exact=True)
    status = panel.get_by_role("status")
    update = panel.get_by_role("button", name="Обновить карточку", exact=True)
    post_path = f"/api/suppliers/{catalog.known_id}/refresh"
    posts = []

    def is_refresh(message):
        return message.request.method == "POST" and urlsplit(message.url).path == post_path

    page.on("request", lambda request: posts.append(request) if request.method == "POST"
            and urlsplit(request.url).path.endswith("/refresh") else None)
    update.focus()
    with page.expect_response(is_refresh) as queued:
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
    assert queued.value.status == 202
    first_job = queued.value.json()["id"]
    expect(status).to_contain_text("в очереди")
    expect(update).to_be_disabled()
    assert len(posts) == 1

    with source.hold(HOME) as collecting:
        running.start()
        assert collecting.wait(6), "Worker did not contact the controlled source"
        expect(status).to_contain_text("Проверяем источники")
    expect(status).to_contain_text("Часть источников", timeout=15_000)
    expect(panel.get_by_text("Попытка завершена", exact=False).locator("time")).to_be_visible()
    first_result = results(panel)
    expect(first_result.get_by_text("HTTP 404", exact=False)).to_be_visible()
    expect(first_result.get_by_text("Изменилось", exact=True)).to_be_visible()
    expect(first_result.get_by_text("Не удалось подтвердить повторно", exact=True).first).to_be_visible()
    old_date = confirmed_at(first_result, "Документы", DOCUMENTS)
    assert old_date == OBSERVED
    assert confirmed_at(first_result, "Минимальная партия", HOME) > OBSERVED
    offer_minimum(page, 450)
    assert set(source.hits) == {HOME, DOCUMENTS}

    source.page(DOCUMENTS, documents_page())
    with page.expect_response(is_refresh) as limited:
        update.click()
    assert limited.value.status == 429
    assert limited.value.headers["location"].endswith(first_job)
    assert int(limited.value.headers["retry-after"]) > 0
    expect(panel.get_by_text("Повторная проверка доступна через", exact=False)).to_be_visible()
    expect(update).to_be_enabled(timeout=70_000)
    with page.expect_response(is_refresh) as recovered:
        update.click()
    assert recovered.value.status == 202
    assert recovered.value.json()["id"] != first_job
    expect(status).to_have_text("Проверка завершена.", timeout=15_000)
    second_result = results(panel)
    assert confirmed_at(second_result, "Документы", DOCUMENTS) > old_date
    reloaded_neighbor = card(page, neighbor["id"], neighbor["name"])
    assert reloaded_neighbor == before_neighbor
    assert set(source.hits) == {HOME, DOCUMENTS}


def negotiation(page: Page, product: str):
    return page.get_by_role("combobox", name=f"Статус общения: {KNOWN_NAME}, {product}", exact=True)


def weekly_result(capsys):
    assert collection(["weekly", "--wait", "--timeout", "45"]) == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records[-1]["state"] == "succeeded"
    return records[-1]


def test_e12_weekly_catalog_keeps_buyer_work(
    new_context, stand: Stand, demo_data: dict, worker_source, capsys,
):
    running, source = worker_source
    catalog = running.seed(demo_data, weekly=True)
    assert catalog.old_id is not None
    source.page(HOME, home_page(425))
    source.page(DOCUMENTS, documents_page())
    source.page(OLD, archived_profile())
    source.page(DIRECTORY, directory_page())
    source.page(DUPLICATE, profile_page(DUPLICATE, KNOWN_NAME, "Мука из каталога", INN))
    source.page(NEW, profile_page(NEW, NEW_NAME, "Мука от новой компании"))
    note = "Направлен запрос на 500 кг, уточнить доставку в пятницу."
    category_name = "Контрольная ржаная смесь"
    expected_statuses = {
        "anna": {FLOUR: "in_contact", SUGAR: "declined"},
        "boris": {FLOUR: "no_response", SUGAR: "ready"},
    }

    anna, boris, guest = (new_context().new_page() for _ in range(3))
    for username, page in (("anna", anna), ("boris", boris)):
        card(page, catalog.known_id, KNOWN_NAME)
        sign_in(page, stand, username)
        expect(page.get_by_role("heading", name=KNOWN_NAME, exact=True)).to_be_visible()
        for product, value in expected_statuses[username].items():
            control = negotiation(page, product)
            control.select_option(value)
            expect(control).to_have_value(value)
    anna.get_by_role("button", name=f"Добавить в подборку: {KNOWN_NAME}, {FLOUR}", exact=True).click()
    selection_count(anna, 1)
    anna.goto("/")
    anna.get_by_role("button", name="Добавить категорию", exact=True).click()
    dialog = anna.get_by_role("dialog", name="Добавить категорию", exact=True)
    dialog.get_by_role("textbox", name="Название категории").fill(category_name)
    dialog.get_by_role("button", name="Добавить", exact=True).click()
    expect(dialog).to_be_hidden()

    card(guest, catalog.known_id, KNOWN_NAME)
    offer_minimum(guest, 500)
    comments = guest.get_by_role("region", name="Комментарии к поставщику", exact=True)
    comments.get_by_role("textbox", name="Публичный комментарий", exact=True).fill(note)
    comments.get_by_role("button", name="Добавить комментарий", exact=True).click()
    expect(comments.get_by_text(note, exact=True)).to_be_visible()
    card(guest, catalog.old_id, OLD_NAME)
    old_url = guest.url

    running.start()
    weekly = weekly_result(capsys)
    summary = weekly["summary"]
    assert str(catalog.known_id) in summary["changed_company_ids"]
    assert str(catalog.known_id) in summary["merged_company_ids"]
    assert len(summary["new_company_ids"]) == 1
    assert set(source.hits) == {HOME, DOCUMENTS, OLD, DIRECTORY, DUPLICATE, NEW}
    hits = list(source.hits)
    assert weekly_result(capsys)["id"] == weekly["id"]
    assert source.hits == hits

    assert operator(["merge", "--keep", str(catalog.known_id), "--duplicate", str(catalog.old_id)]) == 0
    guest.goto("/")
    search(guest, "Мука")
    categories = guest.get_by_role("combobox", name="Категория товара", exact=True)
    author = demo_data["buyers"]["anna"]["display_name"]
    categories.click()
    expect(guest.get_by_role("option", name=f"{category_name} · {author}", exact=True)).to_be_visible()
    categories.press("Escape")
    discovered = supplier_row(guest, NEW_NAME)
    expect(discovered).to_have_count(1)
    new_id = summary["new_company_ids"][0]
    expect(discovered.get_by_role("link", name=NEW_NAME, exact=True)).to_have_attribute(
        "href", re.compile(rf"^/suppliers/{new_id}(?:[?#]|$)"),
    )
    expect(supplier_row(guest, OLD_NAME)).to_have_count(0)
    guest.goto(old_url)
    expect(guest).to_have_url(re.compile(rf"/suppliers/{catalog.known_id}(?:[?#]|$)"))
    offer_minimum(guest, 425)
    expect(guest.get_by_text(note, exact=True)).to_have_count(1)

    for username, page in (("anna", anna), ("boris", boris)):
        card(page, catalog.known_id, KNOWN_NAME)
        for product, value in expected_statuses[username].items():
            expect(negotiation(page, product)).to_have_value(value)
        expect(page.get_by_text(note, exact=True)).to_be_visible()
    open_selection(anna)
    selection_count(anna, 1)
    selected = supplier_row(anna, KNOWN_NAME)
    expect(selected.get_by_text(FLOUR, exact=True)).to_be_visible()
    expect(selected.get_by_text(re.compile(r"425\s*кг"))).to_be_visible()
    expect(selected.get_by_role("link", name=KNOWN_NAME, exact=True)).to_have_attribute(
        "href", re.compile(rf"[?&]offer_id={catalog.flour_offer_id}(?:[&#]|$)"),
    )
