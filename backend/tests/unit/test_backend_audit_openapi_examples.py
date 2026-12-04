import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from goulash.main import create_app

EXAMPLES = Path(__file__).resolve().parents[3] / "contracts" / "examples"
REFRESH = "/api/suppliers/{id}/refresh"


@pytest.mark.parametrize(("scenario", "expected_failure"), [
    ("case-insensitive", None),
    ("missing-location-example", "отсутствует обязательный заголовок location"),
    ("missing-location-declaration", "заголовок location отсутствует в OpenAPI"),
    ("missing-cooldown-location", "отсутствует обязательный заголовок location"),
    ("wrong-location", "response.header.location"),
    ("unexpected-location", "Location допустим только при refresh_rate_limited"),
    ("bad-retry-after", "response.header.retry-after"),
    ("undocumented-status", "Без описания | refresh/queued: HTTP 418"),
])
def test_openapi_examples_cli_enforces_response_headers_and_status(tmp_path, scenario, expected_failure):
    folder = tmp_path / "examples"
    shutil.copytree(EXAMPLES, folder, ignore=shutil.ignore_patterns("__pycache__"))
    schema = create_app().openapi()
    examples_file = folder / "refresh.json"
    examples = json.loads(examples_file.read_text())
    queued = examples["queued"]["response"]
    cooldown = examples["too-soon-after-refresh"]["response"]
    if scenario == "case-insensitive":
        queued["headers"]["lOcAtIoN"] = queued["headers"].pop("Location")
        cooldown["headers"]["retry-after"] = cooldown["headers"].pop("Retry-After")
    elif scenario == "missing-location-example":
        del queued["headers"]["Location"]
    elif scenario == "missing-location-declaration":
        del schema["paths"][REFRESH]["post"]["responses"]["202"]["headers"]["Location"]
    elif scenario == "missing-cooldown-location":
        del cooldown["headers"]["Location"]
    elif scenario == "wrong-location":
        queued["headers"]["Location"] = "/api/refresh-jobs/invalid"
    elif scenario == "unexpected-location":
        examples["refresh-queue-full"]["response"]["headers"]["Location"] = queued["headers"]["Location"]
    elif scenario == "bad-retry-after":
        cooldown["headers"]["Retry-After"] = "0"
    elif scenario == "undocumented-status":
        queued["status"] = 418
    examples_file.write_text(json.dumps(examples))
    schema_file = tmp_path / "openapi.json"
    schema_file.write_text(json.dumps(schema))

    result = subprocess.run(
        [sys.executable, str(folder / "verify.py"), "openapi", "--schema", str(schema_file)],
        capture_output=True, text=True, timeout=15,
    )
    if expected_failure is None:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert expected_failure in result.stdout
