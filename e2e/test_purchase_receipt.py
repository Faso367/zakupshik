"""Acknowledge, receive, and repeat an order through both private buyer sessions."""

import re
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import Browser, Page, Route, expect

from .stand import Stand
from .test_purchase_draft import choose, create_order
from .ui import sign_in


def rubles(amount: int) -> re.Pattern:
    number = f"{amount:,}".replace(",", r"\s*")
    return re.compile(rf"{number}\s*₽")


@pytest.mark.parametrize(("buyer", "width", "bags", "bag_weight"), [
    ("anna", 320, 4, 25), ("boris", 1280, 3, 40),
])
def test_purchase_receipt_from_offer_to_history(page: Page, stand: Stand, browser: Browser,
                                               buyer: str, width: int, bags: int, bag_weight: int):
    price_per_bag = 1600
    shipment_cost = 600
    received_shipment_cost = 625
    planned_goods = price_per_bag * bags
    actual_total = int(Decimal(98) / bag_weight * price_per_bag + received_shipment_cost)
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    page.get_by_role("navigation", name="Закупки").get_by_role("link", name="Заказы", exact=True).click()
    expect(page.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
    sign_in(page, stand, buyer)
    order_path = create_order(page)
    api_order = "/api/me/purchase-orders/" + order_path.rsplit("/", 1)[-1]
    positions = page.get_by_role("table", name="Позиции заказа", exact=True)
    expect(positions.get_by_role("columnheader", name="Количество", exact=True)).to_be_visible()
    line = positions.locator("tbody tr").first
    choose(line, "Товар", "мука пшеничная", "Мука пшеничная Товар · Мука · Поставщик Б")
    choose(line, "Единица", "кг", "Килограмм")
    line.get_by_label("Количество", exact=True).fill("100")
    page.get_by_label("Город или регион доставки", exact=True).select_option(label="Екатеринбург")
    page.get_by_label("Адрес доставки", exact=True).fill("ул. Примерная, 1")
    today = datetime.now(ZoneInfo("Asia/Yekaterinburg")).date()
    page.get_by_label("Нужно к", exact=True).fill((today + timedelta(days=3)).isoformat())
    page.get_by_role("button", name="Рассчитать", exact=True).click()
    expect(page.get_by_text("Пока нет полной сметы для этого заказа.")).to_be_visible()

    issue = page.locator("article").filter(has=page.get_by_role("heading", name="Мука пшеничная · Поставщик Б"))
    issue.get_by_text("Уточнить единицу", exact=True).click()
    issue.get_by_role("combobox", name="Единица продажи", exact=True).select_option("bag")
    issue.get_by_label(re.compile("Доступно к заказу|Остаток")).fill(str(bags))
    issue.get_by_label(re.compile("Вес мешка|Количество в упаковке")).fill(str(bag_weight))
    issue.get_by_label(re.compile("Минимальная партия|Минимум")).fill("0")
    issue.get_by_role("button", name="Сохранить условия", exact=True).click()

    # A price per bag and a receipt in kg exercise the conversion using the frozen package size.
    items = page.get_by_role("table", name="Цены товаров").first
    price = items.locator("details").filter(has_text="Уточнить цену · Мука пшеничная · Поставщик Б")
    price.locator("summary").click()
    price.get_by_label(re.compile(r"^Цена, ₽/")).fill(str(price_per_bag))
    price.get_by_label("НДС", exact=True).select_option("included")
    price.get_by_role("button", name="Сохранить ответ", exact=True).click()
    expect(items.get_by_role("cell", name=rubles(planned_goods))).to_be_visible()

    shipment = page.get_by_role("region", name="Отгрузка · Поставщик Б", exact=True).first
    shipment.get_by_text("Уточнить доставку · Поставщик Б", exact=True).click()
    shipment.get_by_label("Стоимость доставки, ₽ за рейс", exact=True).fill(str(shipment_cost))
    shipment.get_by_label("НДС", exact=True).select_option("included")
    shipment.get_by_label("Обещанная дата доставки", exact=True).fill((today + timedelta(days=1)).isoformat())
    shipment.get_by_label("Доставка по адресу подтверждена", exact=True).check()
    shipment.get_by_role("button", name="Сохранить ответ", exact=True).click()
    expect(page.get_by_text(re.compile(r"Лучшая полная смета.*" + rubles(planned_goods + shipment_cost).pattern))).to_be_visible()
    confirm = page.get_by_role("button", name="Согласовать вариант", exact=True)
    if bags * bag_weight > 100:
        expect(confirm).to_be_disabled()
        page.get_by_role("checkbox", name=re.compile("Подтверждаю запас|Согласен.*запас")).check()
    confirm.click()
    expect(page.get_by_text("Ожидаем поставку", exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_text("Ожидаем поставку", exact=True)).to_be_visible()
    page.get_by_role("button", name="Принять поставку", exact=True).click()
    expect(page.get_by_role("heading", name="Приёмка поставки", exact=True)).to_be_visible()
    receipt = page.get_by_role("table", name="Позиции поставки", exact=True)
    flour = receipt.get_by_role("row").filter(has_text="Мука пшеничная")
    expect(flour.get_by_label(re.compile("Цена за единицу"))).to_have_value(str(price_per_bag))
    flour.get_by_label(re.compile("Получено")).fill("98")
    page.get_by_label("Поставщик Б, ₽", exact=True).fill(str(received_shipment_cost))
    expect(page.get_by_label("Фактический итог с НДС")).to_have_text(rubles(actual_total))
    assert page.evaluate("document.documentElement.scrollWidth") == width
    page.get_by_label("Дата получения", exact=True).fill(today.isoformat())
    save_receipt = page.get_by_role("button", name="Сохранить сделку", exact=True)
    committed = []
    if buyer == "anna":
        def drop_acknowledgement(route: Route):
            response = route.fetch()
            assert response.ok, response.status
            committed.append(response.json()["id"])
            route.abort()

        page.route(re.compile(r"/receive$"), drop_acknowledgement, times=1)
        save_receipt.click()
        expect(page.get_by_role("alert")).to_contain_text("Повторите попытку.")
        expect(flour.get_by_label(re.compile("Получено"))).to_have_value("98")
    save_receipt.click()

    expect(page).to_have_url(re.compile(r"/purchases/[0-9a-f-]{36}$"))
    expect(page.get_by_text(rubles(actual_total)).first).to_be_visible()
    deal_path = urlsplit(page.url).path
    api_deal = "/api/me/purchase-deals/" + deal_path.rsplit("/", 1)[-1]
    saved = page.request.get(api_deal)
    assert saved.ok, saved.status
    deal = saved.json()
    if committed:
        assert committed == [deal["id"]]
    assert deal["order_id"] == api_order.rsplit("/", 1)[-1]
    assert deal["total"] == {"amount": str(actual_total), "currency": "RUB"}
    assert deal["allocations"][0]["quantity"] == "98"
    assert deal["allocations"][0]["unit_price"] == str(price_per_bag)
    assert deal["allocations"][0]["price_unit"] == "bag"
    assert deal["shipments"][0]["cost"]["amount"] == str(received_shipment_cost)

    isolated = browser.new_context(base_url=stand.base_url)
    try:
        other = isolated.new_page()
        other.goto(deal_path)
        expect(other.get_by_role("heading", name="Вход для закупщика")).to_be_visible()
        sign_in(other, stand, "boris" if buyer == "anna" else "anna")
        expect(other.get_by_text(re.compile("Сделка не найдена"))).to_be_visible()
        assert other.request.get(api_deal).status == 404
        assert other.request.get(api_order).status == 404
    finally:
        isolated.close()

    page.get_by_role("navigation", name="Закупки").get_by_role("link", name="История", exact=True).click()
    expect(page.get_by_role("heading", name="История закупок", exact=True)).to_be_visible()
    page.locator(f'a[href="{deal_path}"]').click()
    page.get_by_role("button", name="Повторить заказ", exact=True).click()
    expect(page).to_have_url(re.compile(r"/orders/[0-9a-f-]{36}$"))
    assert urlsplit(page.url).path != order_path
    expect(page.get_by_text("Черновик", exact=True)).to_be_visible()
    expect(positions.locator("tbody tr").first.get_by_label("Количество", exact=True)).to_have_value("100")
    expect(page.get_by_label("Адрес доставки", exact=True)).to_have_value("ул. Примерная, 1")
    expect(page.get_by_label("Нужно к", exact=True)).to_have_value("")
    assert page.request.get(api_deal).json() == deal
