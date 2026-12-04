from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path
import socket
from time import monotonic

import pytest

from goulash.application.import_catalog import Page, SourceError
from goulash.infrastructure.sources.http import HttpClient, _resolve
from goulash.infrastructure.sources.pilot import PILOT_ADAPTERS, PILOT_BINDINGS

PAGES = Path(__file__).parents[1] / "fixtures" / "sources" / "b05_pilot"
NAMES = ("torgmuka", "torgmuka-card", "zernoopt", "azalit")
OBSERVED = datetime(2026, 12, 4, 10, tzinfo=UTC)


def parse(index, transform=lambda text: text):
    spec, binding = PILOT_BINDINGS[index]
    markup = transform((PAGES / (NAMES[index] + ".html")).read_text(encoding="utf-8"))
    return PILOT_ADAPTERS[spec.adapter].parse(binding, Page(binding.url, markup.encode(), OBSERVED))


def facts(snapshot):
    return {fact.kind: fact for fact in snapshot.facts}


@pytest.mark.parametrize(
    ("replacement", "expected"),
    [
        ("<p>Вся продукция сертифицирована и соответствует ГОСТам.</p>", "claimed"),
        ('<a href="/files/doc.pdf">Декларация на муку</a>', "linked"),
        ("", None),
    ],
)
def test_u06_distinguishes_document_proof(replacement, expected):
    supplier = parse(0, lambda markup: markup.replace("<p>Вся продукция сертифицирована и соответствует ГОСТам.</p>", replacement))
    document = facts(supplier).get("documents")
    if expected is None:
        assert document is None
    else:
        assert document.value["kind"] == expected
        assert document.excerpt
        assert document.value.get("url") == ("https://torgmuka.ru/files/doc.pdf" if expected == "linked" else None)


def test_pilot_minimum_zone_scope_and_contacts():
    home, card, zerno, azalit = (parse(i) for i in range(4))
    assert card.offer_binding_key == home.binding.external_key
    assert {zone.territory_code for zone in home.delivery} == {"ekaterinburg", "sverdlovsk-oblast"}
    assert facts(home)["minimum_order"].value == facts(card)["minimum_order"].value == {
        "value": "250", "unit": "kg", "value_kg": "250",
    }
    assert {contact.kind for contact in card.contacts} == {"phone", "email"}
    assert "package_weight" not in facts(card)
    assert zerno.delivery == () and zerno.company_facts[0].kind == "office_address"
    assert facts(zerno)["price"].value == {"kind": "on_request"}
    assert {item.kind for item in zerno.identifiers} == {"inn", "ogrn"}
    assert "minimum_order" not in facts(zerno)
    assert "price" not in facts(azalit)
    assert facts(azalit)["minimum_order"].value == {"value": "5000", "unit": "kg", "value_kg": "5000"}
    assert facts(azalit)["package_weight"].value["value"] == "50"
    assert azalit.delivery[0].territory_code is None
    assert azalit.contacts[0].kind == "phone"


def test_u08_successful_field_removal_and_parse_error_differ():
    missing = parse(2, lambda markup: markup.replace(", цена по запросу", ""))
    assert "price" not in facts(missing)
    with pytest.raises(SourceError) as error:
        parse(2, lambda _: "<html><title>Страница временно недоступна</title></html>")
    assert (error.value.code, error.value.http_status) == ("parse_error", 200)


def response(status=200, *, headers=None, body=b"", content_type="text/html; charset=UTF-8"):
    result = Message()
    result["Content-Type"] = content_type
    for key, value in (headers or {}).items():
        result[key] = value
    return status, result, body


def wire(monkeypatch, client, responses):
    calls = []

    def exchange(host, path, deadline, limit):
        calls.append((host, path))
        return responses[host, path]

    monkeypatch.setattr(client, "_exchange", exchange)
    return calls


def test_torgmuka_robots_query_rule(monkeypatch):
    client = HttpClient(("torgmuka.ru",), min_interval=0)
    calls = wire(monkeypatch, client, {
        ("torgmuka.ru", "/robots.txt"): response(body=b"User-agent: *\nDisallow: /?\n", content_type="text/plain"),
        ("torgmuka.ru", "/"): response(body=b"home"),
        ("torgmuka.ru", "/vizitka/"): response(body=b"card"),
    })
    assert client.fetch("https://torgmuka.ru/").body == b"home"
    assert client.fetch("https://torgmuka.ru/vizitka/").body == b"card"
    with pytest.raises(SourceError, match="robots.txt") as denied:
        client.fetch("https://torgmuka.ru/?s=flour")
    assert denied.value.code == "robots_denied"
    assert calls == [("torgmuka.ru", "/robots.txt"), ("torgmuka.ru", "/"), ("torgmuka.ru", "/vizitka/")]


@pytest.mark.parametrize("target", ("http://a.example/next", "https://b.example/", "https://a.example:8080/", "https://a.example@127.0.0.1/"))
def test_redirect_policy_runs_before_following(monkeypatch, target):
    client = HttpClient(("a.example",), min_interval=0)
    calls = wire(monkeypatch, client, {
        ("a.example", "/robots.txt"): response(404),
        ("a.example", "/"): response(302, headers={"Location": target}),
    })
    with pytest.raises(SourceError) as rejected:
        client.fetch("https://a.example/")
    assert rejected.value.code == "url_not_permitted"
    assert calls == [("a.example", "/robots.txt"), ("a.example", "/")]


def test_permitted_redirect_checks_destination_robots(monkeypatch):
    client = HttpClient(("a.example", "b.example"), min_interval=0)
    calls = wire(monkeypatch, client, {
        ("a.example", "/robots.txt"): response(404),
        ("a.example", "/"): response(302, headers={"Location": "https://b.example/private"}),
        ("b.example", "/robots.txt"): response(body=b"User-agent: *\nDisallow: /private\n", content_type="text/plain"),
    })
    with pytest.raises(SourceError) as rejected:
        client.fetch("https://a.example/")
    assert rejected.value.code == "robots_denied"
    assert calls[-1] == ("b.example", "/robots.txt")


@pytest.mark.parametrize("ip", ("127.0.0.1", "169.254.169.254", "10.0.0.1", "::ffff:127.0.0.1", "ff02::1"))
def test_dns_rejects_nonpublic_answers_even_with_one_public_address(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [
        (socket.AF_INET, 0, 0, "", ("1.1.1.1", 443)), (socket.AF_INET, 0, 0, "", (ip, 443)),
    ])
    with pytest.raises(SourceError) as rejected:
        _resolve("a.example", monotonic() + 2)
    assert rejected.value.code == "address_not_public"


def test_robots_failure_closes_access_and_retry_after_is_available(monkeypatch):
    client = HttpClient(("a.example", "b.example"), min_interval=0)
    calls = wire(monkeypatch, client, {
        ("a.example", "/robots.txt"): response(503),
        ("b.example", "/robots.txt"): response(404),
        ("b.example", "/"): response(429, headers={"Retry-After": "30"}),
    })
    with pytest.raises(SourceError) as unavailable:
        client.fetch("https://a.example/")
    assert unavailable.value.code == "robots_unavailable"
    assert ("a.example", "/") not in calls
    with pytest.raises(SourceError) as throttled:
        client.fetch("https://b.example/")
    assert throttled.value.retry_after == timedelta(seconds=30)
    assert throttled.value.http_status == 429


def test_robots_html_challenge_closes_access(monkeypatch):
    client = HttpClient(("a.example",), min_interval=0)
    calls = wire(monkeypatch, client, {
        ("a.example", "/robots.txt"): response(body=b"<html>Temporarily unavailable</html>"),
    })
    with pytest.raises(SourceError) as unavailable:
        client.fetch("https://a.example/")
    assert unavailable.value.code == "robots_unavailable"
    assert calls == [("a.example", "/robots.txt")]


def test_request_budget_counts_robots_and_redirects(monkeypatch):
    client = HttpClient(("a.example",), min_interval=0, max_requests=2)
    calls = wire(monkeypatch, client, {
        ("a.example", "/robots.txt"): response(404),
        ("a.example", "/"): response(302, headers={"Location": "/next"}),
    })
    with pytest.raises(SourceError) as rejected:
        client.fetch("https://a.example/")
    assert rejected.value.code == "request_budget"
    assert calls == [("a.example", "/robots.txt"), ("a.example", "/")]


def test_rejects_wrong_pilot_landing_page():
    spec, binding = PILOT_BINDINGS[-1]
    with pytest.raises(SourceError) as rejected:
        PILOT_ADAPTERS[spec.adapter].parse(binding, Page("https://m.opt-union.ru/", b"", OBSERVED))
    assert rejected.value.code == "identity_mismatch"
