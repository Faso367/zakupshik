"""FZ03 on the private stand, with real orders and independent buyer sessions."""

import re

import pytest
from playwright.sync_api import Page, expect

from .stand import Stand
from .test_purchase_draft import choose, create_order
from .ui import sign_in


@pytest.mark.parametrize(("buyer", "width", "tariff", "total"), [
    ("anna", 320, "0", "6420"),
    ("boris", 1280, "600", "7020"),
])
def test_fz03_saves_calculates_and_reopens_a_quoted_estimate(page: Page, stand: Stand, buyer, width, tariff, total):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/orders")
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, buyer)
    order_path = create_order(page)
    endpoint = "/api/me/purchase-orders/" + order_path.rsplit("/", 1)[-1]
    page.get_by_label("Город или регион доставки", exact=True).select_option(label="Екатеринбург")
    page.get_by_label("Адрес доставки", exact=True).fill("ул. Примерная, 1")
    page.get_by_label("Нужно к", exact=True).fill("2099-12-10")
    line = page.get_by_role("row", name="Позиция 1", exact=True)
    choose(line, "Товар", "мука пшеничная", "Мука пшеничная Товар · Мука · Поставщик Б")
    choose(line, "Единица", "кг", "Килограмм")
    line.get_by_label("Количество", exact=True).fill("100")
    calculate = page.get_by_role("button", name="Рассчитать", exact=True)
    calculate.click()
    expect(page.get_by_text("Пока нет полной сметы для этого заказа.")).to_be_visible()
    expect(page.get_by_role("heading", name="Мука пшеничная · Поставщик Б", exact=True)).to_be_visible()
    initial = page.request.get(endpoint + "/calculation").json()
    assert initial["revision"] == 2 and initial["variants"] == []
    (issue,) = initial["item_issues"]
    assert issue["reason"] == "sale_unit_unknown"
    assert issue["offer_id"] == stand.data["offers"]["b_flour"]["id"]

    # Set sale terms through the API here to exercise reloading a stale calculation.
    token = page.request.get("/api/session").json()["csrf_token"]
    result = page.request.put(f"{endpoint}/quotes/{issue['quote_target_id']}", headers={"X-CSRF-Token": token}, data={
        "revision": 2, "calculation_id": initial["id"], "kind": "offer", "sale_unit": "kg",
        "minimum": "0", "stock": "100",
    })
    assert result.status == 200 and result.json()["revision"] == 3
    page.reload()
    expect(page.get_by_text("Сохранённая смета устарела. Рассчитайте заказ заново.")).to_be_visible()
    calculate.click()

    product = page.get_by_role("table", name="Цены товаров")
    item_editor = product.locator("details").filter(has_text="Уточнить цену · Мука пшеничная · Поставщик Б")
    item_editor.locator("summary").click()
    item_editor.get_by_label("Цена, ₽/кг", exact=True).fill("64,20")
    item_editor.get_by_label("НДС", exact=True).select_option("included")
    item_editor.get_by_role("button", name="Сохранить ответ", exact=True).click()
    expect(product.get_by_role("cell", name=re.compile(r"64,2\s*₽\x2fкг"))).to_be_visible()
    expect(product.get_by_role("cell", name=re.compile(r"6\s*420\s*₽"))).to_be_visible()
    expect(page.get_by_text("Пока нет полной сметы для этого заказа.")).to_be_visible()

    shipment = page.get_by_role("region", name="Отгрузка · Поставщик Б", exact=True)
    shipment.get_by_text("Уточнить доставку · Поставщик Б", exact=True).click()
    shipment.get_by_label("Стоимость доставки, ₽ за рейс", exact=True).fill(tariff)
    shipment.get_by_label("НДС", exact=True).select_option("included")
    shipment.get_by_label("Обещанная дата доставки", exact=True).fill("2099-12-09")
    shipment.get_by_label("Доставка по адресу подтверждена", exact=True).check()
    shipment.get_by_label("Внешняя доставка", exact=True).check()
    shipment.get_by_role("button", name="Сохранить ответ", exact=True).click()
    best = page.get_by_text("Лучшая полная смета", exact=False)
    expect(best).to_be_visible()
    final = page.request.get(endpoint + "/calculation").json()
    (variant,) = final["variants"]
    assert variant["total"] == {"amount": total, "currency": "RUB"}
    assert variant["id"] == final["best_variant_id"] and final["revision"] == 5
    assert variant["shipments"][0]["cost"]["amount"] == tariff
    assert page.evaluate("document.documentElement.scrollWidth") == width

    product.get_by_role("link", name="Доставка и склад", exact=True).click()
    expect(page.get_by_role("heading", name="Поставщик Б", exact=True)).to_be_visible()
    page.get_by_role("link", name="К смете", exact=True).click()
    expect(page).to_have_url(re.compile(re.escape(order_path) + rf"\?variant_id={variant['id']}$"))
    expect(best).to_be_visible()
    assert page.request.get(endpoint + "/calculation").json()["id"] == final["id"]
