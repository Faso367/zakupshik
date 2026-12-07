"""Shared actions through the buyer-facing UI."""

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from playwright.sync_api import Locator, Page, expect

if TYPE_CHECKING:
    from e2e.stand import Stand


def sign_in(page: Page, stand: "Stand", username: str) -> None:
    login_heading = page.get_by_role("heading", name="Вход для закупщика")
    if not login_heading.is_visible():
        if urlsplit(page.url).path == "/":
            expect(page.get_by_role("button", name="Найти", exact=True)).to_be_enabled()
        page.get_by_role("link", name="Войти", exact=True).click()
    expect(login_heading).to_be_visible()
    page.get_by_label("Логин", exact=True).fill(username)
    page.get_by_label("Пароль", exact=True).fill(stand.passwords[username])
    page.get_by_role("button", name="Войти", exact=True).click()
    header = page.get_by_role("banner")
    expect(header.get_by_text(stand.data["buyers"][username]["display_name"], exact=True)).to_be_visible()
    expect(login_heading).to_be_hidden()


def sign_out(page: Page) -> None:
    button = page.get_by_role("button", name="Выйти", exact=True)
    button.click()
    expect(page.get_by_role("button", name=re.compile(r"^(?:Выйти|Выход…)"))).to_be_hidden()


def search(page: Page, category: str, *, territory: str = "Любая территория",
           quantity: int | None = None, unit: str = "кг") -> None:
    category_input = page.get_by_role("combobox", name="Категория товара", exact=True)
    category_option = category_input.locator("option").filter(has_text=re.compile(rf"^\s*{re.escape(category)}(?:\s*·.*)?\s*$"))
    expect(category_option).to_be_attached()
    category_input.select_option(value=category_option.get_attribute("value"))
    page.get_by_role("combobox", name="Город или регион доставки", exact=True).select_option(label=territory)
    amount = page.get_by_label("Количество", exact=True)
    if quantity is not None:
        if not amount.is_visible():
            page.get_by_text("Уточнить объём закупки", exact=True).click()
        amount.fill(str(quantity))
        page.get_by_role("combobox", name="Единица", exact=True).select_option(label=unit)
    elif amount.is_visible():
        amount.clear()
    page.get_by_role("button", name="Найти", exact=True).click()


def supplier_row(page: Page, name: str) -> Locator:
    return page.get_by_role("article", name=name, exact=True)


def open_supplier(page: Page, name: str) -> None:
    supplier_row(page, name).get_by_role("link", name=name, exact=True).click()
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()


def open_selection(page: Page) -> None:
    page.get_by_role("link", name=re.compile(r"^Подборка(?:,|$)")).click()
    expect(page).to_have_url(re.compile(r"/(?:selection|login)(?:[?#]|$)"))


def selection_count(page: Page, expected: int) -> None:
    expect(page.get_by_role("link", name=f"Подборка, выбрано: {expected}", exact=True)).to_be_visible()


def offer_button(scope: Page | Locator, company: str, product: str, *, warehouse: str | None = None,
                 selected: bool = False) -> Locator:
    action = "Убрать из подборки" if selected else "Добавить в подборку"
    subject = f"{company}, {product}" + (f", склад {warehouse}" if warehouse else "")
    return scope.get_by_role("button", name=f"{action}: {subject}", exact=True)


def select_offer(page: Page, company: str, product: str, *, warehouse: str | None = None) -> None:
    offer_button(page, company, product, warehouse=warehouse).click()
    expect(offer_button(page, company, product, warehouse=warehouse, selected=True)).to_have_attribute(
        "aria-pressed", "true",
    )
