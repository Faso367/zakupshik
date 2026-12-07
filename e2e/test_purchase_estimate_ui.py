"""FZ03 through the real backend and each private buyer session."""

import re
from uuid import UUID

import pytest
from playwright.sync_api import Locator, Page, expect
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from goulash.infrastructure.postgres.catalog_models import Contact, Fact

from .stand import Stand
from .test_purchase_draft import choose, create_order
from .ui import sign_in, sign_out


@pytest.fixture(autouse=True)
def measure_flour(stand: Stand):
    # Change one published minimum in the private fixture, so the 60 + 40 kg split is possible.
    engine = create_engine(stand.database_url)
    try:
        with Session(engine) as db, db.begin():
            fact = db.scalars(select(Fact).where(Fact.offer_id == UUID(stand.data["offers"]["a_east"]["id"]),
                                                Fact.kind == "minimum_order")).one()
            fact.value = {"value": 60, "unit": "kg"}
            db.add(Contact(company_id=UUID(stand.data["suppliers"]["a"]["id"]), kind="phone", value="+73430000001"))
    finally:
        engine.dispose()


def calculation(page: Page, order_url: str):
    response = page.request.get(f"{order_url}/calculation")
    assert response.ok, response.status
    return response.json()


def seed_confirmed_sale_terms(page: Page, order_url: str, offers: list[tuple[str, str, str | None]]):
    # Set up item/shipment targets through the API. The sale terms editor is outside FZ03.
    csrf = page.request.get("/api/session").json()["csrf_token"]
    for offer_id, stock, minimum in offers:
        snapshot = calculation(page, order_url)
        target = next(issue["quote_target_id"] for issue in snapshot["item_issues"]
                      if issue["offer_id"] == offer_id and issue["reason"] == "sale_unit_unknown")
        saved = page.request.put(f"{order_url}/quotes/{target}", headers={"X-CSRF-Token": csrf}, data={
            "revision": snapshot["revision"], "calculation_id": snapshot["id"], "kind": "offer",
            "sale_unit": "kg", "sale_step": "1", "stock": stock, "minimum": minimum,
        })
        assert saved.ok, saved.status
        updated = page.request.post(f"{order_url}/calculate", headers={"X-CSRF-Token": csrf},
                                    data={"revision": saved.json()["revision"]})
        assert updated.ok, updated.status


def fill_answer(form: Locator, amount_label: str, amount: str):
    form.locator("summary").click()
    form.get_by_label(amount_label, exact=True).fill(amount)
    form.get_by_label("НДС", exact=True).select_option("included")


def fill_flour(page: Page) -> Locator:
    page.get_by_label("Город или регион доставки", exact=True).select_option(label="Екатеринбург")
    row = page.get_by_role("row", name="Позиция 1", exact=True)
    choose(row, "Товар", "мука", "Мука Категория")
    row.get_by_label("Количество", exact=True).fill("100")
    choose(row, "Единица", "кг", "Килограмм")
    return row


@pytest.mark.parametrize(("buyer", "width"), [("anna", 320), ("boris", 1280)])
def test_fz03_split_quote_and_supplier_return(page: Page, stand: Stand, buyer: str, width: int):
    page.set_default_timeout(10000)
    page.set_viewport_size({"width": width, "height": 860})
    page.goto("/")
    page.get_by_role("navigation", name="Закупки").get_by_role("link", name="Заказы", exact=True).click()
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, buyer)
    order_path = create_order(page)
    order_url = f"/api/me/purchase-orders/{order_path.rsplit('/', 1)[-1]}"
    writes = []
    page.on("request", lambda req: writes.append((req.method, req.url.rsplit('/', 1)[-1], req.post_data_json))
            if order_url in req.url and req.method in {"PUT", "POST"} else None)
    calculate = page.get_by_role("button", name="Рассчитать", exact=True)
    row = fill_flour(page)
    calculate.click()
    expect(page.get_by_text("Пока нет полной сметы для этого заказа.")).to_be_visible()
    expect(page.get_by_text("Единицу продажи нужно уточнить у поставщика.").first).to_be_visible()
    expect(page.locator('a[href^="tel:"]').first).to_be_visible()
    expect(page.locator('a[href^="mailto:"]').first).to_be_visible()
    empty = calculation(page, order_url)
    assert empty["variants"] == []
    assert [entry[0] for entry in writes] == ["PUT", "POST"]
    assert writes[0][2]["revision"] + 1 == writes[1][2]["revision"] == empty["revision"]

    seed_confirmed_sale_terms(page, order_url, [
        (stand.data["offers"]["a_east"]["id"], "60", None),
        (stand.data["offers"]["b_flour"]["id"], "40", "1"),
    ])
    page.reload()
    table = page.get_by_role("table", name="Цены товаров")
    split = page.locator("details.variantCard").filter(has_text="разделённая позиция").first
    expect(split.locator("summary").first).to_contain_text("Два поставщика")
    expect(split.get_by_text(re.compile(r"60\sкг · Поставщик А"))).to_be_visible()
    expect(split.get_by_text(re.compile(r"40\sкг · Поставщик Б"))).to_be_visible()
    expect(split.get_by_text(re.compile(r"64,2\s₽/кг"))).to_be_visible()
    expect(table.first.get_by_role("columnheader", name="За единицу")).to_be_visible()
    expect(table.first.get_by_role("columnheader", name="Сумма")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") == width

    price = split.locator("details.quoteEditor").filter(has_text="Уточнить цену · Мука пшеничная · Поставщик А · Восточный")
    writes.clear()
    fill_answer(price, "Цена, ₽/кг", "64,20")
    expect(calculate).to_be_enabled()
    price.get_by_role("button", name="Сохранить ответ").click()
    expect(page.get_by_text("Ответ сохранён.", exact=True)).to_be_visible()
    expect(split.get_by_text(re.compile(r"^3\s852\s₽$"))).to_be_visible()
    assert [entry[0] for entry in writes] == ["PUT", "POST"]
    assert writes[0][2]["kind"] == "item"
    assert writes[0][2]["revision"] + 1 == writes[1][2]["revision"]

    shipment = split.locator("details.quoteEditor").filter(has_text="Уточнить доставку · Поставщик А · Восточный")
    writes.clear()
    fill_answer(shipment, "Стоимость доставки, ₽ за рейс", "0")
    shipment.get_by_label("Доставка по адресу подтверждена").check()
    shipment.get_by_label("Внешняя доставка").check()
    shipment.get_by_label("Обещанная дата доставки").fill("2026-12-10")
    shipment.get_by_role("button", name="Сохранить ответ").click()
    expect(page.get_by_text("Ответ сохранён.", exact=True)).to_be_visible()
    expect(split.get_by_role("region", name="Отгрузка · Поставщик А").get_by_text(re.compile(r"^0\s₽$"))).to_be_visible()
    assert [entry[0] for entry in writes] == ["PUT", "POST"]
    assert writes[0][2]["kind"] == "shipment"
    assert writes[0][2]["revision"] + 1 == writes[1][2]["revision"]
    expect(split.locator("summary").first).to_contain_text("Неполная смета")

    writes.clear()
    shipment.locator("summary").click()
    expect(shipment.get_by_label("Внешняя доставка")).to_be_checked()
    expect(shipment.get_by_label("Доставка по адресу подтверждена")).to_be_checked()
    expect(shipment.get_by_label("Обещанная дата доставки")).to_have_value("2026-12-10")
    shipment.get_by_label("Стоимость доставки, ₽ за рейс").fill("500")
    shipment.get_by_role("button", name="Сохранить ответ").click()
    expect(split.get_by_role("region", name="Отгрузка · Поставщик А").get_by_text(re.compile(r"^500\s₽$"))).to_be_visible()
    assert writes[0][2]["method"] == "external" and writes[0][2]["coverage_confirmed"] is True
    assert writes[0][2]["arrives_by"] == "2026-12-10"

    b_price = split.locator("details.quoteEditor").filter(has_text="Уточнить цену · Мука пшеничная · Поставщик Б")
    fill_answer(b_price, "Цена, ₽/кг", "65")
    b_price.get_by_role("button", name="Сохранить ответ").click()
    expect(split.get_by_text(re.compile(r"^2\s600\s₽$"))).to_be_visible()
    b_shipping = split.locator("details.quoteEditor").filter(has_text="Уточнить доставку · Поставщик Б")
    fill_answer(b_shipping, "Стоимость доставки, ₽ за рейс", "400")
    b_shipping.get_by_label("Доставка по адресу подтверждена").check()
    b_shipping.get_by_role("button", name="Сохранить ответ").click()
    expect(page.get_by_text(re.compile(r"Лучшая полная смета · 7\s352\s₽"))).to_be_visible()

    snapshot = calculation(page, order_url)
    return_id = snapshot["variants"][0]["id"]
    split.get_by_role("link", name="Доставка · Восточный").click()
    expect(page.get_by_role("heading", name="Доставка · Мука пшеничная · Восточный")).to_be_focused()
    page.get_by_role("link", name="К смете", exact=True).click()
    expect(page).to_have_url(re.compile(rf"{re.escape(order_path)}\?variant_id={return_id}$"))
    expect(page.locator("details[data-return-variant]")).to_have_attribute("open", "")
    expect(page.locator("details[data-return-variant] > summary")).to_be_focused()
    shipment.locator("summary").click()
    error_amount = shipment.get_by_label("Стоимость доставки, ₽ за рейс")
    error_amount.fill("575,50")
    # Another tab recalculates at the same revision, replacing the snapshot from under this editor.
    csrf = page.request.get("/api/session").json()["csrf_token"]
    refreshed = page.request.post(f"{order_url}/calculate", headers={"X-CSRF-Token": csrf},
                                  data={"revision": snapshot["revision"]})
    assert refreshed.ok, refreshed.status
    with page.expect_response(lambda response: response.status == 409 and "/quotes/" in response.url):
        shipment.get_by_role("button", name="Сохранить ответ").click()
    expect(page.get_by_text("Смета устарела. Откройте актуальную версию заказа.")).to_be_visible()
    expect(page.get_by_text("Показана предыдущая смета.")).to_be_visible()
    expect(error_amount).to_have_value("575,50")
    expect(shipment.get_by_label("Внешняя доставка")).to_be_checked()
    expect(shipment.get_by_label("Доставка по адресу подтверждена")).to_be_checked()
    expect(shipment.get_by_label("Обещанная дата доставки")).to_have_value("2026-12-10")

    row.get_by_label("Количество", exact=True).fill("101")
    expect(table).to_have_count(0)

    sign_out(page)
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, "boris" if buyer == "anna" else "anna")
    page.goto(order_path + f"?variant_id={return_id}")
    expect(page.get_by_text("Заказ не найден или недоступен.", exact=True)).to_be_visible()
    expect(table).to_have_count(0)
    assert page.request.get(f"{order_url}/calculation").status == 404
