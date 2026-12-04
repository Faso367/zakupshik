import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[3] / "contracts" / "examples"
COMMENTS = "/api/suppliers/30000000-0000-4000-8000-000000000001/comments"
DEFAULT_MESSAGE = "Проверьте параметры запроса."


def test_missing_fields_share_public_code_and_keep_form_messages(client):
    csrf = client.get("/api/session").json()["csrf_token"]
    headers = {"X-CSRF-Token": csrf, "Idempotency-Key": "validation-contract"}
    password = "test-password-should-never-be-echoed"
    cases = (
        (client.get("/api/suppliers"), "category_id", DEFAULT_MESSAGE),
        (client.post("/api/session", json={"password": password}, headers=headers), "username", DEFAULT_MESSAGE),
        (client.post(COMMENTS, json={}, headers=headers), "text", "Введите текст комментария."),
    )
    for response, field, message in cases:
        assert response.status_code == 422
        assert response.json() == {"error": {
            "code": "validation_error", "message": message, "fields": [{"field": field, "code": "required"}],
        }}
        assert response.headers["Cache-Control"] == "no-store"
        assert password not in response.text


def test_existing_comment_example_keeps_field_code_and_message(client):
    example = json.loads((EXAMPLES / "contributions.json").read_text())["comment-empty"]
    headers = {
        "X-CSRF-Token": client.get("/api/session").json()["csrf_token"], "Idempotency-Key": "comment-empty",
    }
    response = client.post(COMMENTS, json=example["request"]["body"], headers=headers)
    assert response.status_code == example["response"]["status"]
    assert response.json() == example["response"]["body"]


def test_session_422_hides_password_even_in_unknown_keys_and_invalid_values(client):
    headers = {"X-CSRF-Token": client.get("/api/session").json()["csrf_token"]}
    password = "should-never-be-echoed" * 20
    response = client.post(
        "/api/session", json={"username": "anna", "password": password, password: True}, headers=headers,
    )
    assert response.status_code == 422
    assert response.json() == {"error": {
        "code": "validation_error", "message": DEFAULT_MESSAGE,
        "fields": [{"field": "password", "code": "invalid"}, {"field": "body", "code": "invalid"}],
    }}
    assert password not in response.text


def test_live_openapi_declares_refresh_location_and_retry_after(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    refresh = paths["/api/suppliers/{id}/refresh"]["post"]["responses"]
    assert refresh["202"]["headers"]["Location"]["required"] is True
    location = refresh["429"]["headers"]["Location"]
    assert not location.get("required", False)
    for code in ("refresh_rate_limited", "refresh_initiator_limited", "refresh_queue_full"):
        assert code in location["description"]
    for path in ("/api/session", "/api/suppliers/{id}/comments", "/api/suppliers/{id}/refresh"):
        retry = paths[path]["post"]["responses"]["429"]["headers"]["Retry-After"]
        assert retry["required"] is True
        assert retry["schema"] == {"type": "integer", "minimum": 1}
