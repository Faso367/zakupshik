"""F02 smoke coverage for the same-origin static build and API proxy."""

from urllib.parse import urlsplit

from playwright.sync_api import Page, expect


def test_f02_static_origin_and_api(page: Page, demo_data: dict):
    crashes, console_errors, assets = [], [], []
    page.on("pageerror", lambda error: crashes.append(str(error)))
    page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
    page.on("response", lambda response: assets.append(response) if "/_nuxt/" in urlsplit(response.url).path else None)

    assert page.goto("/").status == 200
    expect(page.get_by_role("heading", name="Подбор поставщиков")).to_be_visible()
    supplier = demo_data["suppliers"]["a"]
    assert page.goto(f"/suppliers/{supplier['id']}").status == 200
    expect(page.get_by_role("heading", name=supplier["name"], exact=True)).to_be_visible()
    assert page.reload().status == 200
    expect(page.get_by_role("heading", name=supplier["name"], exact=True)).to_be_visible()
    assert {"script", "stylesheet"} <= {response.request.resource_type for response in assets if response.ok}
    assert not [response.url for response in assets if response.status >= 400]
    assert not crashes
    assert not console_errors

    categories = page.request.get("/api/categories")
    assert categories.status == 200
    assert categories.headers["content-type"].startswith("application/json")
    assert {row["id"] for row in categories.json()["items"]} == {row["id"] for row in demo_data["categories"].values()}
    missing = page.request.get("/api/f02-missing")
    assert missing.status == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert page.request.get("/_nuxt/f02-missing.js").status == 404
