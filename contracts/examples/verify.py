"""Expand B01 examples and check the agreed scenarios without a running API."""

import argparse
import json
from pathlib import Path
import re
from unittest import TestCase, main

ROOT = Path(__file__).resolve().parent
SUITES = ("catalog", "selection", "access", "contributions", "refresh")


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


DOCUMENTS = {
    name: json.loads((ROOT / f"{name}.json").read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    for name in (*SUITES, "fixtures")
}


def expand(value, document, active=()):
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            filename, pointer = value["$ref"].split("#/", 1)
            target = filename.removesuffix(".json") if filename else document
            reference = (target, pointer)
            if reference in active:
                raise ValueError(f"Circular reference: {reference}")
            node = DOCUMENTS[target]
            for part in pointer.split("/"):
                node = node[int(part)] if isinstance(node, list) else node[part]
            return expand(node, target, (*active, reference))
        return {key: expand(item, document, active) for key, item in value.items()}
    if isinstance(value, list):
        return [expand(item, document, active) for item in value]
    return value


def example(suite, name):
    return expand(DOCUMENTS[suite][name], suite)


def body(suite, name):
    return example(suite, name)["response"]["body"]


def check_openapi(schema_path):
    """Audit the examples against an exported FastAPI OpenAPI 3.1 document."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012

    document = json.loads(Path(schema_path).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    root = "urn:goulash:openapi"
    registry = Registry().with_resource(root, Resource(contents=document, specification=DRAFT202012))
    operations = [
        (re.compile("/".join(
            r"(?P<" + part[1:-1] + r">[^/]+)" if part.startswith("{") else re.escape(part)
            for part in path.split("/")
        )), methods)
        for path, methods in document["paths"].items()
    ]
    invalid, undocumented = [], []
    checked_requests = checked_responses = 0

    def validate(label, instance, schema, allow_422=False):
        bound = json.loads(json.dumps(schema).replace('"#/components/', f'"{root}#/components/'))
        validator = Draft202012Validator(bound, registry=registry, format_checker=Draft202012Validator.FORMAT_CHECKER)
        error = next(validator.iter_errors(instance), None)
        if error is not None and not allow_422:
            path = ".".join(map(str, error.absolute_path))
            invalid.append(f"{label} {path}: {error.message}")

    def check_headers(label, request, response, declaration):
        status = response["status"]
        headers = {name.lower(): value for name, value in response.get("headers", {}).items()}
        declared = {name.lower(): spec for name, spec in declaration.get("headers", {}).items()}
        required = {name for name, spec in declared.items() if spec.get("required", False)}
        if status == 429:
            required.add("retry-after")
        if request["method"] == "POST" and request["path"].endswith("/refresh"):
            body = response.get("body")
            error = body.get("error") if isinstance(body, dict) else None
            cooldown = status == 429 and isinstance(error, dict) and error.get("code") == "refresh_rate_limited"
            if status == 202 or cooldown:
                required.add("location")
            elif status == 429 and "location" in headers:
                invalid.append(f"{label}: Location допустим только при refresh_rate_limited")

        for name in sorted(required):
            if name not in declared:
                invalid.append(f"{label}: заголовок {name} отсутствует в OpenAPI")
            if name not in headers:
                invalid.append(f"{label}: отсутствует обязательный заголовок {name}")
        for name in sorted(declared.keys() & headers.keys()):
            value, schema = headers[name], declared[name]["schema"]
            # HTTP examples use wire strings even for numeric OpenAPI headers.
            if schema.get("type") == "integer" and isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
                value = int(value)
            validate(f"{label} response.header.{name}", value, schema)

    for suite in SUITES:
        for name in DOCUMENTS[suite]:
            label = f"{suite}/{name}"
            exchange = example(suite, name)
            request, response = exchange["request"], exchange["response"]
            status = response["status"]
            for pattern, methods in operations:
                match = pattern.fullmatch(request["path"])
                if match is not None and (operation := methods.get(request["method"].lower())) is not None:
                    break
            else:
                invalid.append(f"{label}: операция {request['method']} {request['path']} отсутствует")
                continue
            checked_requests += 1
            query = request.get("query", {})
            headers = {key.lower(): value for key, value in request.get("headers", {}).items()}
            params = {"path": match.groupdict(), "query": query, "header": headers}
            declarations = operation.get("parameters", [])
            allowed_query = {parameter["name"] for parameter in declarations if parameter["in"] == "query"}
            if unknown := query.keys() - allowed_query:
                invalid.append(f"{label}: неизвестные query-параметры {', '.join(sorted(unknown))}")
            for parameter in declarations:
                location, key = parameter["in"], parameter["name"]
                values = params.get(location, {})
                normalized = key.lower() if location == "header" else key
                if normalized in values:
                    validate(f"{label} {location}.{key}", values[normalized], parameter["schema"], status == 422)
                elif parameter.get("required", False) and status != 422:
                    invalid.append(f"{label}: отсутствует {location}.{key}")

            expected_body = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if expected_body is not None:
                validate(f"{label} request.body", request.get("body"), expected_body, status == 422)
            elif "body" in request:
                invalid.append(f"{label}: API не принимает тело запроса")
            responses = operation["responses"]
            declaration = None
            if type(status) is int and 100 <= status <= 599:
                declaration = responses.get(str(status), responses.get(f"{status // 100}XX", responses.get("default")))
            if declaration is None:
                undocumented.append(f"{label}: HTTP {status}")
                continue
            expected = declaration.get("content", {}).get("application/json", {}).get("schema")
            if expected is not None:
                validate(f"{label} response.body", response.get("body"), expected)
            elif response.get("body") is not None:
                invalid.append(f"{label}: JSON отсутствует в OpenAPI для HTTP {status}")
            check_headers(label, request, response, declaration)
            checked_responses += 1
    print(f"Запросы {checked_requests}. Ответы по OpenAPI {checked_responses}. "
          f"Расхождения {len(invalid)}. Ответы без описания {len(undocumented)}.")
    for item in invalid:
        print(f"Расхождение | {item}")
    for item in undocumented:
        print(f"Без описания | {item}")
    return bool(invalid or undocumented)


class Examples(TestCase):
    def test_examples_are_expandable(self):
        for suite in SUITES:
            for name in DOCUMENTS[suite]:
                with self.subTest(suite=suite, name=name):
                    entry = example(suite, name)
                    self.assertTrue(entry["request"]["path"].startswith("/api/"))
                    self.assertIn(entry["request"]["method"], {"GET", "POST", "PUT", "DELETE"})
                    response = entry["response"]
                    self.assertIn(response["status"], {200, 201, 202, 401, 403, 404, 409, 422, 429, 503})
                    if response["status"] >= 400:
                        self.assertTrue({"error", "detail"} & response["body"].keys())

    def test_catalog_purchase_and_condition_evidence(self):
        query = example("catalog", "flour-500")["request"]["query"]
        self.assertEqual((query["territory_code"], query["quantity"], query["quantity_unit"]), ("ekaterinburg", 500, "kg"))
        verified, clarify = body("catalog", "flour-500")["items"]
        self.assertEqual([verified["assessment"]["result"], clarify["assessment"]["result"]], ["eligible", "clarify"])
        card = body("catalog", "supplier-card")
        flour, sugar = card["products"]
        east, west = flour["offers"]
        self.assertEqual(verified["offer"], east["offer"])
        self.assertEqual(verified["assessment"], east["assessment"])
        self.assertEqual(verified["contact"], card["contact"])
        self.assertTrue(card["contact"]["href"].startswith("mailto:"))
        minimum = east["offer"]["minimum_order"]
        self.assertEqual((minimum["value"], minimum["unit"]), (500, "kg"))
        self.assertIn("500 кг", minimum["evidence"]["quote"])
        delivery = east["offer"]["delivery"]
        self.assertIn(query["territory_code"], delivery["territory_codes"])
        self.assertIn("Екатеринбург", delivery["evidence"]["quote"])
        self.assertNotEqual(minimum["evidence"]["url"], delivery["evidence"]["url"])
        self.assertEqual(west["assessment"], {"result": "ineligible", "minimum": "exceeds", "delivery": "excluded"})
        self.assertEqual(west["offer"]["minimum_order"]["value"] * 1000, 1000)
        self.assertEqual(west["offer"]["minimum_order"]["unit"], "t")
        self.assertNotEqual(east["offer"]["id"], west["offer"]["id"])
        self.assertEqual(east["offer"]["supplier_product_id"], west["offer"]["supplier_product_id"])
        self.assertNotEqual(flour["product"]["id"], sugar["product"]["id"])
        self.assertIsNone(delivery["lead_time"])
        self.assertEqual(delivery["schedule"]["days_per_week"], 6)
        self.assertEqual((east["offer"]["price"]["amount"], east["offer"]["price"]["currency"]), (64.2, "RUB"))
        self.assertEqual(sugar["offers"][0]["offer"]["price"]["kind"], "on_request")
        self.assertEqual(east["offer"]["documents"]["kind"], "linked")
        self.assertEqual(sugar["offers"][0]["offer"]["documents"]["kind"], "claimed")
        self.assertEqual(body("catalog", "category-and-territory")["items"][0]["product"]["id"], sugar["product"]["id"])

    def test_catalog_unknown_empty_mismatch_and_error(self):
        _, unknown = body("catalog", "flour-500")["items"]
        office = body("catalog", "office-only")
        self.assertIsNotNone(office["office_address"])
        self.assertEqual(office["products"][0]["offers"][0]["offer"], unknown["offer"])
        self.assertIsNone(unknown["offer"]["minimum_order"])
        self.assertIsNone(unknown["offer"]["delivery"])
        self.assertEqual(unknown["offer"]["price"]["kind"], "unknown")
        self.assertEqual(unknown["assessment"], {"result": "clarify", "minimum": "unknown", "delivery": "unknown"})
        for name, status in (("empty-category", 200), ("known-mismatch", 200), ("invalid-quantity", 422),
                             ("read-failed", 503), ("missing-card", 404)):
            with self.subTest(name=name):
                response = example("catalog", name)["response"]
                self.assertEqual(response["status"], status)
                self.assertEqual(response["body"].get("items"), [] if status == 200 else None)

    def test_selection_mutates_one_offer_and_counts_companies(self):
        offers = DOCUMENTS["fixtures"]["offers"]
        selected = set()
        company_counts = [1, 1, 1, 1, 1, 0, 1, 1, 2, 2]
        names = ("put-east", "put-east-again", "put-west", "delete-east", "delete-east-again", "delete-west",
                 "put-flour", "put-sugar", "put-b-flour", "delete-sugar")
        for name, count in zip(names, company_counts):
            with self.subTest(name=name):
                exchange = example("selection", name)
                request = exchange["request"]
                offer_id = request["path"].split("/")[-1]
                self.assertIn(offer_id, {offer["id"] for offer in offers.values()})
                if request["method"] == "PUT":
                    selected.add(offer_id)
                else:
                    selected.discard(offer_id)
                state = exchange["response"]["body"]
                actual_ids = {item["offer"]["id"] for group in state["groups"] for item in group["items"]}
                self.assertEqual(actual_ids, selected)
                self.assertEqual(state["total_companies"], count)
                self.assertEqual(state["filtered_companies"], count)
                self.assertEqual(count, len({group["supplier"]["id"] for group in state["groups"]}))
        self.assertEqual(selected, {offers["a_east"]["id"], offers["b_flour"]["id"]})

    def test_filters_and_comparison(self):
        flour = DOCUMENTS["fixtures"]["categories"]["flour"]["id"]
        for name, companies in (("flour-filter", 2), ("compare-flour", 2), ("confirmed-filter", 1),
                                ("compare-blocked", 1), ("clear-filter", 2)):
            with self.subTest(name=name):
                state = body("selection", name)
                self.assertEqual(state["total_companies"], 2)
                self.assertEqual(state["filtered_companies"], companies)
                self.assertEqual(state["can_compare"], companies >= 2)
                self.assertEqual(len(state["groups"]), 0 if name == "compare-blocked" else companies)
                if name != "clear-filter":
                    for group in state["groups"]:
                        for item in group["items"]:
                            self.assertEqual(item["product"]["category_id"], flour)
        self.assertEqual(body("selection", "compare-flour")["groups"], body("selection", "flour-filter")["groups"])
        self.assertEqual(sum(len(group["items"]) for group in body("selection", "clear-filter")["groups"]), 3)
        for name in ("max-minimum", "max-price", "document-link", "free-threshold", "work-area", "with-comments"):
            self.assertEqual(body("catalog", name)["items"], body("catalog", "flour-500")["items"][:1])

    def test_sessions_guest_and_private_scope(self):
        self.assertIsNone(body("access", "guest")["buyer"])
        anna, boris = [body("access", f"login-{name}") for name in ("anna", "boris")]
        self.assertNotEqual(anna["buyer"]["id"], boris["buyer"]["id"])
        self.assertNotEqual(anna["csrf_token"], boris["csrf_token"])
        self.assertIsNone(body("access", "revoked-session")["buyer"])
        for name in ("selection", "compare", "select", "remove", "status", "category", "candidate"):
            self.assertEqual(example("access", "guest-cannot-" + name)["response"]["status"], 401)
        self.assertEqual(example("selection", "write-without-csrf")["response"]["status"], 403)
        self.assertEqual(example("access", "login-without-csrf")["response"]["status"], 403)
        self.assertEqual(example("access", "invalid-login")["response"]["status"], 401)
        self.assertEqual(example("catalog", "status-requires-buyer")["response"]["status"], 401)
        self.assertEqual(body("selection", "boris-deletes-own"), body("selection", "boris-own-list"))
        self.assertEqual(body("selection", "anna-second-session"), body("selection", "delete-sugar"))
        for who, statuses in (("anna", ["in_contact", "declined"]), ("boris", ["no_response", "not_contacted"])):
            card = body("selection", f"{who}-card")
            self.assertEqual([entry["contact_status"] for entry in card["products"]], statuses)
            self.assertEqual(card["supplier"]["updated_at"], DOCUMENTS["fixtures"]["suppliers"]["a"]["updated_at"])
        self.assertEqual(body("selection", "anna-catalog-by-status")["items"][0]["contact_status"], "in_contact")
        self.assertEqual(body("selection", "boris-catalog-by-status")["items"], [])
        for name in ("guest", "login-anna", "login-boris", "logout"):
            headers = example("access", name)["response"]["headers"]
            self.assertEqual(headers["Cache-Control"], "no-store")
            for attribute in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
                self.assertIn(attribute, headers["Set-Cookie"])

    def test_guest_comments_and_manual_candidates(self):
        suite = "contributions"
        first, retry, second = [body(suite, name) for name in ("guest-post", "guest-retry", "guest-same-text-new-key")]
        self.assertEqual(first, retry)
        self.assertEqual(first["comment"]["text"], second["comment"]["text"])
        self.assertNotEqual(first["comment"]["id"], second["comment"]["id"])
        self.assertEqual(body(suite, "guest-read-clean-browser")["count"], 2)
        self.assertEqual(body(suite, "b-unchanged")["count"], 0)
        self.assertEqual(example(suite, "comment-csrf-required")["response"]["status"], 403)
        category = body(suite, "create-category")
        self.assertEqual(category["author"]["display_name"], "Анна")
        self.assertEqual(example(suite, "duplicate-category")["response"]["status"], 409)
        self.assertIn(category, body(suite, "public-category")["items"])
        self.assertFalse(body(suite, "empty-new-category")["items"])
        first = body(suite, "minimal-candidate")
        self.assertEqual(first, body(suite, "retry-candidate"))
        self.assertEqual(first["supplier"]["author"]["display_name"], "Борис")
        self.assertEqual(first["supplier"]["verification"], "unverified")
        self.assertIsNone(first["supplier"]["source_url"])
        self.assertIsNone(first["supplier"]["updated_at"])
        self.assertEqual(len(body(suite, "catalog-any-territory")["items"]), 2)
        manual, = body(suite, "catalog-manual-territory")["items"]
        self.assertEqual(manual["assessment"]["delivery"], "manual")
        self.assertEqual(manual["offer"]["delivery"]["evidence"]["origin"], "manual")
        self.assertEqual(manual["offer"]["delivery"]["free_delivery_from"], {"value": 20, "unit": "t"})
        self.assertFalse(body(suite, "catalog-money-threshold")["items"])
        self.assertFalse(body(suite, "catalog-confirmed-territory")["items"])
        self.assertEqual(body(suite, "boris-candidates")["total_companies"], 2)
        self.assertEqual(body(suite, "anna-candidates-empty")["total_companies"], 0)

    def test_refresh_outcomes_and_dates(self):
        suite = "refresh"
        names = ("queued", "running", "already-running", "fully-succeeded", "field-removed", "partial", "full-failure")
        jobs = {name: body(suite, name) for name in names}
        self.assertEqual(len({job["id"] for job in jobs.values()}), 1)
        self.assertEqual(jobs["running"], jobs["already-running"])
        self.assertEqual(jobs["queued"]["status"], "queued")
        self.assertEqual(jobs["running"]["status"], "running")
        location = f"/api/refresh-jobs/{jobs['queued']['id']}"
        for name in ("queued", "already-running"):
            self.assertEqual(example(suite, name)["response"]["headers"]["Location"], location)
        retry = body(suite, "retry-queued")
        self.assertEqual(retry["id"], jobs["queued"]["id"])
        self.assertEqual(retry["status"], "queued")
        self.assertNotIn("finished_at", retry)
        self.assertTrue(retry["sources"])
        cooldown = example(suite, "too-soon-after-refresh")["response"]
        self.assertEqual(cooldown["status"], 429)
        self.assertGreater(int(cooldown["headers"]["Retry-After"]), 0)
        self.assertEqual(cooldown["headers"]["Location"], location)
        for name, code in (
            ("refresh-initiator-limited", "refresh_initiator_limited"), ("refresh-queue-full", "refresh_queue_full"),
        ):
            rejected = example(suite, name)["response"]
            self.assertEqual(rejected["status"], 429)
            self.assertEqual(rejected["body"]["error"]["code"], code)
            self.assertGreater(int(rejected["headers"]["Retry-After"]), 0)
            self.assertNotIn("Location", rejected["headers"])
        self.assertEqual(example(suite, "refresh-csrf-required")["response"]["status"], 403)
        supplier = DOCUMENTS["fixtures"]["suppliers"]["a"]
        self.assertTrue(all(job["supplier_id"] == supplier["id"] for job in jobs.values()))
        old_date = supplier["updated_at"]
        self.assertEqual(jobs["fully-succeeded"]["status"], "succeeded")
        self.assertGreater(jobs["fully-succeeded"]["last_success_at"], old_date)
        self.assertEqual(
            jobs["fully-succeeded"]["fact_outcomes"][0]["current_value"],
            {"value": "450", "unit": "kg", "value_kg": "450"},
        )
        partial = jobs["partial"]
        self.assertEqual(partial["status"], "partial")
        self.assertEqual([item["status"] for item in partial["sources"]], ["succeeded", "failed"])
        self.assertEqual(partial["fact_outcomes"][1]["last_confirmed_at"], old_date)
        failed = jobs["full-failure"]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["last_success_at"], old_date)
        self.assertEqual(failed["sources"][0]["error"], {"code": "parse_error", "http_status": 200})
        self.assertTrue(all(fact["last_confirmed_at"] == old_date for fact in failed["fact_outcomes"]))
        withdrawn = jobs["field-removed"]["fact_outcomes"][0]
        self.assertEqual(withdrawn["status"], "withdrawn")
        self.assertIsNone(withdrawn["current_value"])
        self.assertEqual(withdrawn["previous"]["last_confirmed_at"], old_date)
        card = body(suite, "card-after-failure")
        self.assertEqual(card["supplier"]["updated_at"], old_date)
        self.assertEqual(card["last_refresh"]["status"], "failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "show", "openapi"))
    parser.add_argument("suite", nargs="?", choices=SUITES)
    parser.add_argument("name", nargs="?")
    parser.add_argument("--schema", help="Path to the exported OpenAPI JSON")
    args = parser.parse_args()
    if args.command == "check" and not args.suite:
        main(argv=[__file__, "-v"])
    elif args.command == "show" and args.suite and args.name:
        print(json.dumps(example(args.suite, args.name), ensure_ascii=False, indent=2))
    elif args.command == "openapi" and args.schema and not args.suite:
        raise SystemExit(check_openapi(args.schema))
    else:
        parser.error("Use check, show SUITE EXAMPLE, or openapi --schema FILE")
