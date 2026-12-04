from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path

import pytest

from goulash.application.import_catalog import Page, SourceError, prepare_import
from goulash.infrastructure.sources.productcenter import ProductCenter


class FixturePages:
    folder = Path(__file__).resolve().parents[1] / "fixtures" / "sources" / "productcenter"

    def __init__(self):
        self.by_url = {}
        self.by_key = {}
        self.requests = []
        for line in (self.folder / "manifest.jsonl").read_text().splitlines():
            row = json.loads(line)
            page = Page(
                row["url"], (self.folder / (row["key"] + ".html")).read_bytes(),
                datetime.fromisoformat(row["retrieved_at"]),
            )
            self.by_url[page.url] = self.by_key[row["key"]] = page

    def fetch(self, url):
        self.requests.append(url)
        return self.by_url[url]


def test_discovery_uses_the_main_listing_and_visits_each_profile_once():
    client = FixturePages()
    first = client.by_key["list-1"]
    fake = b"""<aside><div class="cards"><div class="card_item firm"><div class="ci_main">
    <i data-item-type="1" data-item-id="9999"></i>
    <div class="text"><a class="link" href="/producers/9999/unrelated">Unrelated</a></div>
    </div></div></div></aside>"""
    client.by_url[first.url] = replace(first, body=first.body + fake)
    adapter = ProductCenter()

    bindings = list(adapter.discover(client, (first.url, client.by_key["list-3"].url)))

    assert "producer:673:product:13956" in {binding.external_key for binding in bindings}
    assert {binding.url for binding in bindings} <= {page.url for page in client.by_key.values()}
    assert len({binding.external_key for binding in bindings}) == len(bindings)
    assert client.requests.count(client.by_key["673"].url) == 1
    assert all("9999" not in request for request in client.requests)
    assert all("11324" not in item.external_key for item in bindings)


def test_profile_has_own_product_contact_and_evidence_with_no_delivery_guess():
    client = FixturePages()
    adapter = ProductCenter()
    page = client.by_key["673"]
    binding = adapter.binding_for_profile(page)
    snapshot = prepare_import(binding, client, adapter)

    assert snapshot.product_name == "Макароны ТМ «МакСтори»"
    assert snapshot.category_name == "Макароны"
    assert snapshot.observed_at == page.observed_at
    assert snapshot.page_url == page.url
    assert any(contact.kind == "form" and contact.value == page.url for contact in snapshot.contacts)
    assert {item.kind: item.value for item in snapshot.company_facts}["company_locality"] == "Екатеринбург"
    assert snapshot.facts[0].value["url"].endswith("/13956/makarony-i-makaronnyie-izdieliia-optom-makstori")
    assert snapshot.facts[0].excerpt == snapshot.product_name
    assert not snapshot.delivery and snapshot.warehouse is None
    assert {(item.kind, item.value) for item in snapshot.identifiers} == {
        ("inn", "6671258440"), ("ogrn", "1086671006619"),
    }


def test_refresh_does_not_replace_missing_product_with_another_product():
    client = FixturePages()
    adapter = ProductCenter()
    page = client.by_key["673"]
    binding = adapter.binding_for_profile(page)
    changed = replace(page, body=page.body.replace(b'data-item-id="13956"', b'data-item-id="13957"'))
    with pytest.raises(SourceError) as caught:
        adapter.parse(binding, changed)
    assert caught.value.code == "product_not_present"


def test_binding_cannot_follow_a_redirect_to_another_producer_or_scope():
    client = FixturePages()
    adapter = ProductCenter()
    with pytest.raises(SourceError) as caught:
        adapter.parse(adapter.binding_for_profile(client.by_key["673"]), client.by_key["6537"])
    assert caught.value.code == "identity_mismatch"
    with pytest.raises(SourceError) as caught:
        adapter.binding_for_profile(client.by_key["11324"])
    assert caught.value.code == "out_of_scope"
