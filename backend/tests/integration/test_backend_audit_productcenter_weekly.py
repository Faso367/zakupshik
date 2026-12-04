from email.message import Message
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from goulash.application.refresh import JobState
from goulash.bootstrap import create_session_factory
from goulash.infrastructure.postgres.weekly import PostgresWeeklyRuns, configure_discovery
from goulash.infrastructure.sources.productcenter import HOST, SPEC
from goulash.worker import Worker, _default_client

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sources" / "productcenter"
LISTING = "/producers/r-svierdlovskaia-obl-209/c-iekatierinburg-3746/catalog-produkty-pitaniia-45"


@pytest.mark.parametrize(("page", "expected_state", "expected_error"), [
    ("explicit-empty", JobState.SUCCEEDED, None),
    ("bare-container", JobState.FAILED, "parse_error"),
    ("changed-cards", JobState.FAILED, "parse_error"),
    ("http-404", JobState.FAILED, "http_status"),
])
def test_productcenter_listing_state_reaches_weekly_summary(test_engine, page, expected_state, expected_error):
    listing = BeautifulSoup((FIXTURES / "list-1.html").read_bytes(), "html.parser")
    cards = listing.select_one("#center > .cards")
    marker = BeautifulSoup((FIXTURES / "empty-producer-search.html").read_bytes(), "html.parser")
    if page == "explicit-empty":
        cards.replace_with(marker.select_one(".empty-list"))
    elif page == "bare-container":
        cards.clear()
    elif page == "changed-cards":
        listings = cards.select(":scope > .card_item.firm")
        assert listings and listings[0].select_one("a[href^='/producers/']") is not None
        for item in listings:
            item["class"] = ["producer-tile"]
        # A marker beside unrecognized cards cannot certify an empty listing.
        cards.insert_after(marker.select_one(".empty-list"))

    def exchange(host, path, deadline, limit):
        assert host == HOST
        headers = Message()
        if path == "/robots.txt":
            return 200, headers, b"User-agent: *\nAllow: /"
        assert path == LISTING
        headers["Content-Type"] = "text/html; charset=utf-8"
        if page == "http-404":
            return 404, headers, b""
        return 200, headers, listing.encode()

    def client_factory(source):
        client = _default_client(source)
        client.min_interval = 0
        client._exchange = exchange
        return client

    seed = f"https://{HOST}{LISTING}"
    sessions = create_session_factory(test_engine)
    with sessions.begin() as session:
        configure_discovery(session, SPEC, seed)
        run_id = PostgresWeeklyRuns(session).start().id

    worker = Worker(sessions, client_factory=client_factory, productcenter_seeds=(seed,))
    assert worker.run_once()
    with sessions() as session:
        run = PostgresWeeklyRuns(session).get(run_id)
        assert run.state == expected_state
        assert run.summary["new_companies"] == 0
        assert run.summary["discovery_sources"] == 1
        errors = run.summary["source_errors"]
        if expected_error is None:
            assert errors == []
        else:
            error, = errors
            assert error["code"] == expected_error
            assert error["url"] == seed
            assert error["http_status"] == (404 if page == "http-404" else 200)
