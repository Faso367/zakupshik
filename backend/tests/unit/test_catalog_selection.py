from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from goulash.application import catalog
from goulash.domain.contact_status import ContactStatus
from goulash.domain.eligibility import Eligibility, Territory
from goulash.domain.offers import PriceKind, Quantity, Unit

FLOUR = UUID(int=1)
CITY = Territory("ekaterinburg", ("sverdlovsk", "russia"))
REGION = Territory("sverdlovsk", ("russia",))
CHECKED = datetime(2026, 12, 4, tzinfo=UTC)
EVIDENCE = catalog.Evidence("https://a.example/offer", "Доставка по городу", CHECKED)
DELIVERY = catalog.Delivery("supplier", CITY, (), EVIDENCE)


def make_row(company_id, offer_id, *, minimum=500, delivery=(DELIVERY,), name=None):
    company = catalog.Supplier(UUID(int=company_id), name or "Поставщик", "verified", None, None, None, False)
    product = catalog.Product(UUID(int=100 + company_id), company.id, FLOUR, "Мука")
    offer = catalog.Offer(
        UUID(int=offer_id), product.id, None,
        catalog.MinimumOrder(Decimal(minimum), Unit.KG, None),
        catalog.OfferPrice(PriceKind.UNKNOWN), catalog.Documents(catalog.DocumentKind.UNKNOWN),
        delivery,
    )
    return catalog.OfferRow(company, product, offer, None, 0)


class Offers:
    def __init__(self, *rows):
        self.rows = rows

    def offers(self, *, category_id=None, offer_ids=None):
        return tuple(
            row for row in self.rows
            if (category_id is None or row.product.category_id == category_id)
            and (offer_ids is None or row.offer.id in offer_ids)
        )


class Statuses:
    def __init__(self, buyer, status):
        self.buyer = buyer
        self.status = status

    def statuses_for_products(self, buyer_id, product_ids):
        return {product_id: self.status for product_id in product_ids} if self.buyer == buyer_id else {}


def test_u03_search_does_not_combine_offers_and_prefers_confirmed_delivery():
    too_large = make_row(10, 200, minimum=1000, name="А")
    clarify = make_row(10, 201, minimum=200, name="А", delivery=())
    same_company_later_offer = make_row(11, 203, name="Б")
    eligible = make_row(11, 202, name="Б")
    service = catalog.Catalog(Offers(too_large, clarify, same_company_later_offer, eligible))
    matches = service.search(catalog.CatalogFilters(territory=CITY, order=Quantity(Decimal(500), Unit.KG)))
    assert [item.row.offer.id for item in matches] == [eligible.offer.id, clarify.offer.id]
    assert [item.assessment.status for item in matches] == [Eligibility.MATCH, Eligibility.CLARIFY]


def test_u07_selection_counts_distinct_companies_and_keeps_each_selected_offer():
    buyer = UUID(int=80)
    east = make_row(10, 200, name="А")
    west = make_row(10, 201, name="А", delivery=())
    second = make_row(11, 202, minimum=550, name="Б")
    third = make_row(12, 203, minimum=1000, name="В", delivery=())
    service = catalog.Catalog(Offers(west, third, second, east))
    ids = {east.offer.id, west.offer.id, second.offer.id, third.offer.id}
    city = catalog.CatalogFilters(territory=CITY, delivery=catalog.DeliveryFilter.CONFIRMED)
    two = service.selection(ids, city, buyer_id=buyer)
    one = service.selection(ids, replace(city, max_minimum=Quantity(Decimal(500), Unit.KG)), buyer_id=buyer)
    all_selected = service.selection(ids, catalog.CatalogFilters(), buyer_id=buyer)
    assert (two.total_companies, two.filtered_companies, two.can_compare) == (3, 2, True)
    assert (one.total_companies, one.filtered_companies, one.can_compare) == (3, 1, False)
    assert (all_selected.total_companies, all_selected.filtered_companies) == (3, 3)
    assert {item.row.offer.id for item in all_selected.items if item.selected} == ids


def test_private_status_is_scoped_to_buyer_and_product():
    anna = UUID(int=80)
    boris = UUID(int=81)
    east = make_row(10, 200)
    west = make_row(10, 201)
    statuses = Statuses(anna, ContactStatus.IN_CONTACT)
    service = catalog.Catalog(Offers(east, west), statuses)
    query = catalog.CatalogFilters(contact_status=ContactStatus.IN_CONTACT)
    ids = {east.offer.id, west.offer.id}

    anna_view = service.selection(ids, query, buyer_id=anna)
    assert [item.contact_status for item in anna_view.items] == [ContactStatus.IN_CONTACT] * 2
    assert service.selection(ids, query, buyer_id=boris).filtered_companies == 0
    assert service.search(catalog.CatalogFilters())[0].contact_status is None


def test_zone_specific_filter_does_not_borrow_terms_from_another_rule():
    limited = replace(
        DELIVERY, minimum_order=catalog.MinimumOrder(Decimal(600), Unit.KG, EVIDENCE),
        free_delivery_from=catalog.FreeDelivery(Decimal(15_000), "RUB", "По городу", EVIDENCE),
    )
    regional = replace(DELIVERY, territory=REGION)
    row = make_row(10, 200, delivery=(limited, regional))
    service = catalog.Catalog(Offers(row))
    query = catalog.CatalogFilters(territory=CITY, order=Quantity(Decimal(500), Unit.KG))
    assert service.search(query)[0].delivery == regional
    assert service.search(replace(query, max_free_delivery=Quantity(Decimal(20_000), Unit.RUB))) == ()
