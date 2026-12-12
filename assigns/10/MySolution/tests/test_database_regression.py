"""Assign09 regression cases adapted to real authenticated SQLite HTTP requests."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import re
from threading import Barrier
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, FormatChecker

from MySolution.database_app import create_app
from tempfile import TemporaryDirectory
from flask.testing import FlaskClient
SCHEMA = json.loads(Path(__file__).with_name('fixtures').joinpath('assign09.schema.json').read_text(encoding='utf-8'))

BASE = "/api/v1"


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.counter = 0
        self.app, self.client = self.authenticated_app()
        self.client.get(BASE + '/programs')
        account = next(iter(self.app.extensions['database_services']))
        self.service = self.app.extensions['database_services'][account]

    def authenticated_app(self):
        # Test-only clients obtain real accounts/cookies/tokens through HTTP.
        # Workers reuse that session without rotating its shared CSRF context.
        self.counter += 1
        app = create_app(Path(self.tmp.name) / f'store-{self.counter}.sqlite3')
        self.addCleanup(app.extensions['sqlite_database'].close)
        origin = 'http://127.0.0.1:8001'
        app.config['SERVER_NAME'] = '127.0.0.1:8001'
        plain = app.test_client()
        token = plain.get(BASE + '/auth/csrf', headers={'Origin':origin}).json['csrf_token']
        headers = {'Origin':origin, 'X-CSRF-Token':token}
        credentials = {'username':'regression', 'password':'test-only regression river lanterns'}
        assert plain.post(BASE + '/auth/register', json=credentials, headers=headers).status_code == 200
        login = plain.post(BASE + '/auth/login', json=credentials, headers=headers)
        assert login.status_code == 200, login.json
        csrf = login.json['csrf_token']
        cookie = plain.get_cookie('lambda_session', domain='127.0.0.1').value
        class AuthenticatedClient(FlaskClient):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.set_cookie('lambda_session', cookie, domain='127.0.0.1')
            def open(self, *args, **kwargs):
                headers = dict(kwargs.pop('headers', {}) or {})
                headers.update({'Origin':origin, 'X-CSRF-Token':csrf})
                return super().open(*args, headers=headers, **kwargs)
        app.test_client_class = AuthenticatedClient
        return app, app.test_client()

    def fresh_client(self):
        return self.authenticated_app()[1]

    def check(self, response, status, schema=None, code=None):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        if status == 204:
            self.assertEqual(response.data, b"")
            self.assertNotIn("Content-Type", response.headers)
            return None
        self.assertEqual(response.mimetype, "application/json")
        value = response.get_json()
        if code:
            self.assertEqual(value["error"]["code"], code)
            schema = "ErrorResponse"
        if schema is None and status < 400:
            if "program" in value:
                schema = "ProgramResponse"
            elif "collection" in value:
                schema = "CollectionResponse"
            elif "items" in value:
                schema = "CollectionListResponse" if "/collections" in response.request.path else "ProgramListResponse"
        if schema:
            Draft202012Validator({"$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{schema}"},
                                 format_checker=FormatChecker()).validate(value)
        return value

    def program(self, name="Example", source="40 + 2"):
        response = self.client.post(BASE + "/programs", json={"name": name, "source": source})
        record = self.check(response, 201, "ProgramResponse")["program"]
        self.assertEqual(response.headers["ETag"], '"1"')
        self.assertEqual(response.headers["Location"], BASE + "/programs/" + record["id"])
        return record

    def collection(self, name="Checks"):
        response = self.client.post(BASE + "/collections", json={"name": name})
        return self.check(response, 201, "CollectionResponse")["collection"]

    def add_case(self, collection, name="case", expected=None):
        response = self.client.post(BASE + f'/collections/{collection["id"]}/cases',
                                    headers={"If-Match": f'"{collection["revision"]}"'},
                                    json={"name": name, "source": "40 + 2",
                                          "expected": expected or {"kind": "value", "value": "42"}})
        return self.check(response, 201, "CollectionResponse")["collection"]

    def test_health_and_empty_lists(self):
        self.check(self.client.get(BASE + "/health"), 200, "HealthResponse")
        for kind, schema in (("programs", "ProgramListResponse"), ("collections", "CollectionListResponse")):
            value = self.check(self.client.get(BASE + "/" + kind), 200, schema)
            self.assertEqual(value, {"items": [], "next_cursor": None})

    def test_program_crud_and_defaults(self):
        record = self.program("  Example  ")
        self.assertEqual(record["name"], "Example")
        self.assertEqual(record["description"], "")
        self.assertEqual(record["created_at"], record["updated_at"])
        path = BASE + "/programs/" + record["id"]
        self.assertEqual(self.check(self.client.get(path), 200, "ProgramResponse")["program"], record)
        response = self.client.put(path, json={"name": "Renamed", "source": "not valid lambda", "description": "note"},
                                   headers={"If-Match": '"1"'})
        updated = self.check(response, 200, "ProgramResponse")["program"]
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["created_at"], record["created_at"])
        self.assertEqual(response.headers["ETag"], '"2"')
        response = self.client.put(path, json={"name": "Renamed", "source": "not valid lambda"},
                                   headers={"If-Match": '"2"'})
        updated = self.check(response, 200, "ProgramResponse")["program"]
        self.assertEqual(updated["revision"], 3)
        self.assertEqual(updated["description"], "")
        self.check(self.client.delete(path, headers={"If-Match": '"3"'}), 204)
        self.check(self.client.get(path), 404, code="record_not_found")

    def test_collection_crud_preserves_cases(self):
        collection = self.add_case(self.collection())
        path = BASE + "/collections/" + collection["id"]
        response = self.client.put(path, json={"name": "Renamed"}, headers={"If-Match": '"2"'})
        updated = self.check(response, 200, "CollectionResponse")["collection"]
        self.assertEqual(updated["cases"], collection["cases"])
        self.assertEqual(updated["revision"], 3)
        self.assertEqual(self.check(self.client.get(path), 200)["collection"], updated)
        listed = self.check(self.client.get(BASE + "/collections"), 200, "CollectionListResponse")
        self.assertEqual(listed["items"], [updated])
        self.check(self.client.delete(path, headers={"If-Match": '"3"'}), 204)
        case_path = path + "/cases/" + updated["cases"][0]["id"]
        self.check(self.client.delete(case_path), 404, code="record_not_found")
        with self.service.store.transaction():
            self.assertEqual(self.service.store.count(), 0)

    def test_ordered_case_crud(self):
        collection = self.collection()
        for name in ("first", "second", "third"):
            collection = self.add_case(collection, name)
        path = BASE + "/collections/" + collection["id"]
        original_ids = [case["id"] for case in collection["cases"]]
        response = self.client.put(path + "/cases/" + original_ids[1], headers={"If-Match": '"4"'},
                                   json={"name": "edited", "source": "(",
                                         "expected": {"kind": "error", "category": "syntax"}})
        collection = self.check(response, 200, "CollectionResponse")["collection"]
        self.assertEqual(collection["revision"], 5)
        self.assertEqual([case["id"] for case in collection["cases"]], original_ids)
        response = self.client.delete(path + "/cases/" + original_ids[1], headers={"If-Match": '"5"'})
        collection = self.check(response, 200, "CollectionResponse")["collection"]
        self.assertEqual(response.headers["ETag"], '"6"')
        self.assertEqual([case["name"] for case in collection["cases"]], ["first", "third"])
        self.assertEqual(self.client.get(path).json["collection"], collection)

    def test_program_deletion_does_not_change_case_snapshot(self):
        program = self.program()
        collection = self.add_case(self.collection())
        path = BASE + "/programs/" + program["id"]
        self.check(self.client.put(path, headers={"If-Match": '"1"'},
                                   json={"name": "Example", "source": "different"}), 200)
        self.check(self.client.delete(path, headers={"If-Match": '"2"'}), 204)
        actual = self.client.get(BASE + "/collections/" + collection["id"]).json["collection"]
        self.assertEqual(actual, collection)

    def test_missing_wrong_blank_and_unknown_fields(self):
        bodies = [None, [], {}, {"name": "x"}, {"name": " ", "source": "1"},
                  {"name": 5, "source": "1"}, {"name": "x", "source": ""},
                  {"name": "x", "source": None}, {"name": "x", "source": 2},
                  {"name": "x", "source": "1", "description": None},
                  {"name": "x", "source": "1", "id": "invented"},
                  {"name": "x", "source": "1", "revision": 1}]
        for body in bodies:
            with self.subTest(body=body):
                response = self.client.post(BASE + "/programs", data=json.dumps(body), content_type="application/json")
                self.check(response, 400, code="invalid_request")
        self.assertEqual(self.client.get(BASE + "/programs").json["items"], [])

    def test_field_size_limits_and_utf8_bytes(self):
        for field, value in (("name", "n" * 201), ("description", "d" * 2001),
                             ("source", "x" * 65537), ("source", "é" * 32769)):
            with self.subTest(field=field, length=len(value)):
                body = {"name": "x", "source": "1", field: value}
                response = self.client.post(BASE + "/programs", json=body)
                self.check(response, 400, code="invalid_request")
        self.program("n" * 200, "é" * 32768)
        self.program("Whitespace source", " ")

    def test_expected_shapes_and_no_partial_case_change(self):
        collection = self.collection()
        path = BASE + "/collections/" + collection["id"]
        invalid_expected = [{}, {"kind": "value", "value": 42}, {"kind": "error", "category": "runtime"},
                            {"kind": "error", "category": "type", "extra": True},
                            {"kind": "value", "value": "42", "category": "type"},
                            {"kind": "value", "value": "v" * 65537}]
        for expected in invalid_expected:
            self.check(self.client.post(path + "/cases", headers={"If-Match": '"1"'},
                                        json={"name": "case", "source": "1", "expected": expected}),
                       400, code="invalid_request")
            self.assertEqual(self.client.get(path).json["collection"], collection)
        for i, expected in enumerate(({"kind": "value", "value": ""},
                                      {"kind": "error", "category": "type"},
                                      {"kind": "error", "category": "syntax"})):
            collection = self.add_case(collection, str(i), expected)

    def test_duplicate_names_and_scopes(self):
        self.program("Same")
        self.check(self.client.post(BASE + "/programs", json={"name": " Same ", "source": "2"}),
                   409, code="duplicate_name")
        self.program("same")  # Case-sensitive names.
        first = self.add_case(self.collection("Same"), "Same")
        second = self.add_case(self.collection("Other"), "Same")
        self.check(self.client.post(BASE + "/collections", json={"name": " Same "}), 409, code="duplicate_name")
        self.check(self.client.post(BASE + f'/collections/{first["id"]}/cases',
                                    headers={"If-Match": '"2"'},
                                    json={"name": " Same ", "source": "1", "expected": {"kind": "value", "value": "1"}}),
                   409, code="duplicate_name")
        self.assertEqual(second["revision"], 2)

    def test_stale_updates_deletes_and_missing_headers(self):
        for kind in ("programs", "collections"):
            record = self.program() if kind == "programs" else self.collection()
            path = BASE + f'/{kind}/{record["id"]}'
            body = {"name": "updated", **({"source": "2"} if kind == "programs" else {})}
            self.check(self.client.put(path, json=body), 428, code="precondition_required")
            self.check(self.client.delete(path), 428, code="precondition_required")
            self.check(self.client.put(path, json=body, headers={"If-Match": '"1"'}), 200)
            saved = self.client.get(path).json
            for method in ("PUT", "DELETE"):
                response = self.client.open(path, method=method, headers={"If-Match": '"1"'},
                                            **({"json": body} if method == "PUT" else {}))
                value = self.check(response, 409, code="revision_conflict")
                self.assertEqual(value["error"]["current_revision"], 2)
                self.assertEqual(response.headers["ETag"], '"2"')
                self.assertEqual(self.client.get(path).json, saved)

    def test_missing_records_take_precedence_over_revision_headers(self):
        for kind in ("programs", "collections"):
            body = {"name": "x", **({"source": "1"} if kind == "programs" else {})}
            for tag in (None, '"999"', "bad"):
                headers = {} if tag is None else {"If-Match": tag}
                path = BASE + f"/{kind}/missing"
                self.check(self.client.put(path, json=body, headers=headers), 404, code="record_not_found")
                self.check(self.client.delete(path, headers=headers), 404, code="record_not_found")
        collection = self.collection()
        path = BASE + f'/collections/{collection["id"]}/cases/missing'
        self.check(self.client.delete(path), 404, code="record_not_found")
        self.check(self.client.put(path, json={}), 404, code="record_not_found")

    def test_invalid_revision_header_formats(self):
        path = BASE + "/programs/" + self.program()["id"]
        for tag in ("1", 'W/"1"', "*", '"01"', '"0"', '"1", "2"', '"-1"'):
            self.check(self.client.delete(path, headers={"If-Match": tag}), 400, code="invalid_request")
        self.check(self.client.delete(path, headers={"If-Match": '"' + "9" * 5000 + '"'}),
                   409, code="revision_conflict")

    def test_failed_validation_and_duplicate_update_leave_record_unchanged(self):
        first = self.program("first")
        self.program("second")
        path = BASE + "/programs/" + first["id"]
        for body, status, code in (({"name": "second", "source": "2"}, 409, "duplicate_name"),
                                    ({"name": "changed", "source": ""}, 400, "invalid_request")):
            self.check(self.client.put(path, json=body, headers={"If-Match": '"1"'}), status, code=code)
            self.assertEqual(self.client.get(path).json["program"], first)

    def test_stale_case_operations_leave_parent_unchanged(self):
        collection = self.add_case(self.collection())
        path = BASE + f'/collections/{collection["id"]}'
        case_path = path + "/cases/" + collection["cases"][0]["id"]
        body = {"name": "other", "source": "1", "expected": {"kind": "value", "value": "1"}}
        for method, target in (("POST", path + "/cases"), ("PUT", case_path), ("DELETE", case_path)):
            self.check(self.client.open(target, method=method, headers={"If-Match": '"1"'},
                                        **({"json": body} if method != "DELETE" else {})),
                       409, code="revision_conflict")
            self.assertEqual(self.client.get(path).json["collection"], collection)

    def test_json_parsing_and_media_types(self):
        for raw in (b"{", b"", b'{"name":"x","name":"y","source":"1"}',
                    b'{"name":"x","source":NaN}', b'{"name":"x","source":1e999}',
                    b'{"name":"x","source":"\xff"}', b'{"name":"x","source":"\\ud800"}'):
            self.check(self.client.post(BASE + "/programs", data=raw, content_type="application/json"),
                       400, code="invalid_request")
        for media in ("text/plain", "application/problem+json", "application/json; charset=latin-1"):
            self.check(self.client.post(BASE + "/programs", data=b"{}", content_type=media),
                       415, code="unsupported_media_type")
        self.check(self.client.post(BASE + "/collections", data=b'{"name":"utf8"}',
                                    content_type="application/json; charset=UTF-8"), 201)

    def test_body_limit_and_bodyless_methods(self):
        self.check(self.client.post(BASE + "/programs", data=b"x" * 262145, content_type="application/json"),
                   413, code="request_too_large")
        self.check(self.client.get(BASE + "/health", data=b"{}"), 400, code="invalid_request")
        path = BASE + "/programs/" + self.program()["id"]
        self.check(self.client.delete(path, data=b"{}", headers={"If-Match": '"1"'}), 400, code="invalid_request")

    def test_routes_methods_and_path_ids(self):
        for path in ("/unknown", BASE + "/programs/", BASE + "//programs"):
            self.check(self.client.get(path), 404, code="record_not_found")
        for method in ("PATCH", "OPTIONS"):
            response = self.client.open(BASE + "/programs", method=method)
            self.check(response, 405, code="method_not_allowed")
            self.assertEqual(set(response.headers["Allow"].split(", ")), {"GET", "POST"})
        response = self.client.head(BASE + "/programs")
        self.assertEqual(response.status_code, 405)
        self.assertEqual(set(response.headers["Allow"].split(", ")), {"GET", "POST"})
        for record_id in ("bad.id", "x" * 129, "bad%20id"):
            self.check(self.client.get(BASE + "/programs/" + record_id), 400, code="invalid_request")

    def test_query_and_cursor_boundaries(self):
        for kind in ("programs", "collections"):
            for query in ("limit=0", "limit=101", "limit=-1", "limit=1.5", "limit=", "limit=1&limit=2",
                          "cursor=", "cursor=missing", "cursor=bad.token", "cursor=a&cursor=b", "extra=1",
                          "limit=" + "9" * 5000):
                self.check(self.client.get(BASE + f"/{kind}?" + query), 400, code="invalid_request")
        self.check(self.client.get(BASE + "/health?limit=1"), 400, code="invalid_request")
        self.check(self.client.get(BASE + "/programs?limit=100"), 200)

    def test_snapshot_pagination_survives_changes_and_retries(self):
        for name in ("a", "b", "c", "d"):
            self.program(name)
        original = self.client.get(BASE + "/programs").json["items"]
        first = self.check(self.client.get(BASE + "/programs?limit=1"), 200, "ProgramListResponse")
        token = first["next_cursor"]
        for record in original[1:]:
            path = BASE + "/programs/" + record["id"]
            if record == original[1]:
                self.check(self.client.put(path, headers={"If-Match": '"1"'}, json={"name": "edited", "source": "9"}), 200)
            else:
                self.check(self.client.delete(path, headers={"If-Match": '"1"'}), 204)
        self.program("later")
        self.check(self.client.get(BASE + "/collections?cursor=" + token), 400, code="invalid_request")
        self.check(self.client.get(BASE + "/programs?limit=2&cursor=" + token), 400, code="invalid_request")
        second = self.client.get(BASE + "/programs?cursor=" + token).json
        self.assertEqual(self.client.get(BASE + "/programs?limit=1&cursor=" + token).json, second)
        captured = first["items"]
        while token:
            page = self.check(self.client.get(BASE + "/programs?cursor=" + token), 200, "ProgramListResponse")
            captured += page["items"]
            token = page["next_cursor"]
        self.assertEqual(captured, original)
        fresh = self.fresh_client()
        self.check(fresh.get(BASE + "/programs?cursor=" + first["next_cursor"]), 400, code="invalid_request")

    def test_collection_snapshot_includes_original_cases(self):
        self.collection("first")
        second = self.add_case(self.collection("second"))
        page = self.client.get(BASE + "/collections?limit=1").json
        path = BASE + "/collections/" + second["id"]
        self.check(self.client.delete(path, headers={"If-Match": '"2"'}), 204)
        captured = self.check(self.client.get(BASE + "/collections?cursor=" + page["next_cursor"]),
                              200, "CollectionListResponse")
        self.assertEqual(captured["items"], [second])

    def test_record_capacity_and_deletion_frees_space(self):
        with patch("MySolution.database_service.MAX_RECORDS", 3):
            program = self.program()
            collection = self.add_case(self.collection())
            path = BASE + "/collections/" + collection["id"]
            self.check(self.client.post(BASE + "/programs", json={"name": "full", "source": "1"}),
                       409, code="capacity_limit")
            self.check(self.client.post(path + "/cases", headers={"If-Match": '"2"'},
                                        json={"name": "full", "source": "1", "expected": {"kind": "value", "value": "1"}}),
                       409, code="capacity_limit")
            self.assertEqual(self.client.get(path).json["collection"], collection)
            self.check(self.client.delete(BASE + "/programs/" + program["id"], headers={"If-Match": '"1"'}), 204)
            self.program("space available")

    def test_case_capacity(self):
        collection = self.collection()
        for i in range(100):
            collection = self.add_case(collection, str(i))
        path = BASE + "/collections/" + collection["id"]
        self.check(self.client.post(path + "/cases", headers={"If-Match": '"101"'},
                                    json={"name": "overflow", "source": "1", "expected": {"kind": "value", "value": "1"}}),
                   409, code="capacity_limit")
        self.assertEqual(self.client.get(path).json["collection"], collection)

    def test_snapshot_capacity_keeps_existing_cursors(self):
        self.program("first")
        self.program("second")
        with patch("MySolution.database_service.MAX_SNAPSHOTS", 1):
            token = self.client.get(BASE + "/programs?limit=1").json["next_cursor"]
            self.check(self.client.get(BASE + "/programs?limit=1"), 409, code="capacity_limit")
            self.check(self.client.get(BASE + "/programs?cursor=" + token), 200)
            self.check(self.client.get(BASE + "/programs?limit=100"), 200)

    def test_concurrent_updates_exactly_one_succeeds(self):
        for kind in ("programs", "collections"):
            record = self.program() if kind == "programs" else self.collection()
            path = BASE + f'/{kind}/{record["id"]}'
            barrier = Barrier(2)

            def update(name):
                client = self.app.test_client()
                barrier.wait(timeout=5)
                body = {"name": name, **({"source": name} if kind == "programs" else {})}
                return client.put(path, json=body, headers={"If-Match": '"1"'})

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(update, ("writer-a", "writer-b")))
            self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
            current = self.client.get(path).json["program" if kind == "programs" else "collection"]
            self.assertEqual(current["revision"], 2)
            winner = next(response for response in responses if response.status_code == 200)
            self.assertEqual(winner.json["program" if kind == "programs" else "collection"], current)

    def test_internal_failure_is_json_and_does_not_change_record(self):
        record = self.program()
        path = BASE + "/programs/" + record["id"]
        store = self.service.store
        with patch.object(store, "save", side_effect=RuntimeError("private/path secret")):
            with self.assertLogs(self.app.logger, level="ERROR"):
                response = self.client.put(path, headers={"If-Match": '"1"'}, json={"name": "x", "source": "2"})
        self.check(response, 500, code="internal_error")
        self.assertNotIn("secret", response.get_data(as_text=True))
        self.assertEqual(self.client.get(path).json["program"], record)

    def test_concurrent_case_additions_use_parent_revision(self):
        collection = self.collection()
        path = BASE + f'/collections/{collection["id"]}'
        barrier = Barrier(2)

        def add(name):
            client = self.app.test_client()
            barrier.wait(timeout=5)
            return client.post(path + "/cases", headers={"If-Match": '"1"'},
                               json={"name": name, "source": "1", "expected": {"kind": "value", "value": "1"}})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(add, ("a", "b")))
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        saved = self.client.get(path).json["collection"]
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(len(saved["cases"]), 1)

    def test_concurrent_creates_enforce_unique_names(self):
        barrier = Barrier(2)

        def create(_):
            client = self.app.test_client()
            barrier.wait(timeout=5)
            return client.post(BASE + "/programs", json={"name": "same name", "source": "1"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(create, range(2)))
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        self.assertEqual(len(self.client.get(BASE + "/programs").json["items"]), 1)

    def test_store_and_service_return_independent_copies(self):
        collection = self.add_case(self.collection())
        service = self.service
        returned = service.get("collections", collection["id"])
        returned["cases"][0]["source"] = "changed outside the service"
        returned["name"] = "also changed"
        self.assertEqual(service.get("collections", collection["id"]), collection)
        self.assertEqual(self.fresh_client().get(BASE + "/collections").json["items"], [])

    def test_program_update_validation_leaves_all_fields_unchanged(self):
        record = self.program()
        path = BASE + "/programs/" + record["id"]
        valid = {"name": "Example", "source": "40 + 2"}
        invalid_bodies = [
            {}, {"source": "1"}, {"name": "x"},
            *[{**valid, "name": value} for value in (None, False, [], "\t\n", "n" * 201)],
            *[{**valid, "source": value} for value in (None, 42, "", "s" * 65537)],
            *[{**valid, "description": value} for value in ([], "d" * 2001)],
            *[{**valid, key: value} for key, value in (("id", "fake"), ("created_at", "now"),
                                                       ("updated_at", "now"), ("revision", 9))],
        ]
        for body in invalid_bodies:
            with self.subTest(body_fields=list(body)):
                self.check(self.client.put(path, json=body, headers={"If-Match": '"1"'}),
                           400, code="invalid_request")
                self.assertEqual(self.client.get(path).json["program"], record)

    def test_collection_validation_on_create_and_update(self):
        original = self.add_case(self.collection())
        path = BASE + "/collections/" + original["id"]
        bodies = [None, [], {}, {"name": None}, {"name": 1}, {"name": "\t "},
                  {"name": "n" * 201}, {"name": "x", "description": False},
                  {"name": "x", "description": "d" * 2001},
                  *[{"name": "x", field: value} for field, value in (
                      ("id", "fake"), ("revision", 1), ("created_at", "now"),
                      ("updated_at", "now"), ("cases", []), ("source", "1"))]]
        for body in bodies:
            for method, target in (("POST", BASE + "/collections"), ("PUT", path)):
                with self.subTest(method=method, body_type=type(body).__name__):
                    self.check(self.client.open(target, method=method, data=json.dumps(body),
                                                content_type="application/json", headers={"If-Match": '"2"'}),
                               400, code="invalid_request")
                    self.assertEqual(self.client.get(path).json["collection"], original)
                    self.assertEqual(len(self.client.get(BASE + "/collections").json["items"]), 1)

    def test_case_validation_on_add_and_update(self):
        original = self.add_case(self.collection())
        path = BASE + "/collections/" + original["id"]
        case_path = path + "/cases/" + original["cases"][0]["id"]
        valid = {"name": "case", "source": "40 + 2", "expected": {"kind": "value", "value": "42"}}
        bodies = [None, [], {}, *[{key: value for key, value in valid.items() if key != omitted}
                                  for omitted in valid]]
        for field, values in (
            ("name", (False, None, [], " ", "n" * 201)),
            ("source", (None, 1, "", "s" * 65537, "\u00e9" * 32769)),
            ("description", (None, [], "d" * 2001)),
            ("expected", (None, [], {}, {"kind": "value"}, {"kind": "error"},
                          {"kind": "error", "category": "typecheck"},
                          {"kind": "value", "value": "42", "extra": True})),
        ):
            bodies.extend({**valid, field: value} for value in values)
        bodies.extend({**valid, field: value} for field, value in (
            ("id", "fake"), ("revision", 2), ("created_at", "now"), ("program_id", "fake")))
        for body in bodies:
            for method, target in (("POST", path + "/cases"), ("PUT", case_path)):
                with self.subTest(method=method, body_type=type(body).__name__):
                    self.check(self.client.open(target, method=method, data=json.dumps(body),
                                                content_type="application/json", headers={"If-Match": '"2"'}),
                               400, code="invalid_request")
                    self.assertEqual(self.client.get(path).json["collection"], original)

    def test_exact_field_limits_are_accepted(self):
        body = {"name": "n" * 200, "source": "\u00e9" * 32768, "description": "d" * 2000}
        program = self.check(self.client.post(BASE + "/programs", json=body), 201)["program"]
        self.assertEqual(program["source"], body["source"])
        self.assertEqual(program["description"], body["description"])
        collection = self.check(self.client.post(BASE + "/collections", json={
            "name": "n" * 200, "description": "d" * 2000}), 201)["collection"]
        path = BASE + f'/collections/{collection["id"]}/cases'
        case_body = {**body, "expected": {"kind": "value", "value": "v" * 65536}}
        # Send actual UTF-8 rather than JSON \u escapes, which would make the
        # combined boundary fixture exceed the independent HTTP body limit.
        saved = self.check(self.client.post(path, data=json.dumps(case_body, ensure_ascii=False).encode("utf-8"),
                                            content_type="application/json", headers={"If-Match": '"1"'}), 201)["collection"]
        self.assertEqual(saved["cases"][0]["expected"]["value"], "v" * 65536)

    def test_duplicate_collection_and_case_updates_are_atomic(self):
        first = self.add_case(self.collection("first"), "one")
        first = self.add_case(first, "two")
        self.collection("second")
        path = BASE + "/collections/" + first["id"]
        self.check(self.client.put(path, json={"name": " second "}, headers={"If-Match": '"3"'}),
                   409, code="duplicate_name")
        case_path = path + "/cases/" + first["cases"][0]["id"]
        self.check(self.client.put(case_path, headers={"If-Match": '"3"'}, json={
            "name": " two ", "source": "different", "expected": {"kind": "value", "value": "different"}}),
                   409, code="duplicate_name")
        self.assertEqual(self.client.get(path).json["collection"], first)

    def test_case_mutations_require_current_collection_header(self):
        original = self.add_case(self.collection())
        path = BASE + "/collections/" + original["id"]
        case_path = path + "/cases/" + original["cases"][0]["id"]
        body = {"name": "case", "source": "1", "expected": {"kind": "value", "value": "1"}}
        for method, target in (("POST", path + "/cases"), ("PUT", case_path), ("DELETE", case_path)):
            for headers, status, code in (({}, 428, "precondition_required"),
                                           ({"If-Match": "2"}, 400, "invalid_request"),
                                           ({"If-Match": '"1"'}, 409, "revision_conflict")):
                with self.subTest(method=method, status=status):
                    response = self.client.open(target, method=method, headers=headers,
                                                **({"json": body} if method != "DELETE" else {}))
                    self.check(response, status, code=code)
                    self.assertEqual(self.client.get(path).json["collection"], original)

    def test_noop_updates_increment_once_and_preserve_creation_time(self):
        for kind in ("programs", "collections"):
            record = self.program() if kind == "programs" else self.collection()
            original = deepcopy(record)
            path = BASE + f'/{kind}/{record["id"]}'
            body = {key: record[key] for key in ("name", "description")}
            if kind == "programs":
                body["source"] = record["source"]
            with patch("MySolution.database_service.utc_now", return_value="2026-12-01T00:00:00.000000Z"):
                response = self.client.put(path, json=body, headers={"If-Match": '"1"'})
            updated = self.check(response, 200)["program" if kind == "programs" else "collection"]
            self.assertEqual(updated, {**original, "revision": 2, "updated_at": "2026-12-01T00:00:00.000000Z"})
            self.assertEqual(response.headers["ETag"], '"2"')
        collection = self.add_case(self.collection("case revisions"))
        path = BASE + f'/collections/{collection["id"]}/cases/{collection["cases"][0]["id"]}'
        body = {key: value for key, value in collection["cases"][0].items() if key != "id"}
        updated = self.check(self.client.put(path, json=body, headers={"If-Match": '"2"'}), 200)["collection"]
        self.assertEqual(updated["revision"], 3)
        self.assertEqual(updated["cases"], collection["cases"])
        self.assertEqual(updated["created_at"], collection["created_at"])

    def test_list_defaults_page_edges_and_tied_timestamps(self):
        for kind, create in (("programs", self.program), ("collections", self.collection)):
            with patch("MySolution.database_service.utc_now", return_value="2026-11-30T20:00:00Z"):
                records = [create(f"record-{index}") for index in range(101)]
            expected = sorted(records, key=lambda record: record["id"])
            first = self.check(self.client.get(BASE + "/" + kind), 200)
            self.assertEqual(first["items"], expected[:50])
            second = self.check(self.client.get(BASE + f'/{kind}?cursor={first["next_cursor"]}'), 200)
            self.assertEqual(second["items"], expected[50:100])
            last_url = BASE + f'/{kind}?cursor={second["next_cursor"]}'
            last = self.check(self.client.get(last_url), 200)
            self.assertEqual(last, {"items": expected[100:], "next_cursor": None})
            self.assertEqual(self.client.get(last_url).json, last)
            maximum = self.check(self.client.get(BASE + f"/{kind}?limit=100"), 200)
            self.assertEqual(maximum["items"], expected[:100])
            self.assertEqual(self.client.get(BASE + f'/{kind}?cursor={maximum["next_cursor"]}').json["items"], expected[100:])

    def test_collection_snapshot_preserves_edited_metadata_and_cases(self):
        self.collection("first")
        second = self.add_case(self.collection("second"))
        third = self.add_case(self.collection("third"))
        first_page = self.client.get(BASE + "/collections?limit=1").json
        second_path = BASE + "/collections/" + second["id"]
        self.check(self.client.put(second_path, json={"name": "renamed"}, headers={"If-Match": '"2"'}), 200)
        self.check(self.client.put(second_path + "/cases/" + second["cases"][0]["id"],
                                   headers={"If-Match": '"3"'}, json={"name": "new case name", "source": "99",
                                   "expected": {"kind": "value", "value": "99"}}), 200)
        self.check(self.client.delete(BASE + "/collections/" + third["id"], headers={"If-Match": '"2"'}), 204)
        self.collection("added after snapshot")
        page = self.check(self.client.get(BASE + f'/collections?cursor={first_page["next_cursor"]}'), 200)
        self.assertEqual(page["items"], [second])
        last = self.check(self.client.get(BASE + f'/collections?cursor={page["next_cursor"]}'), 200)
        self.assertEqual(last, {"items": [third], "next_cursor": None})

    def test_unknown_ids_and_case_errors_leave_existing_collection_unchanged(self):
        collection = self.add_case(self.collection())
        path = BASE + "/collections/" + collection["id"]
        for kind in ("programs", "collections"):
            self.check(self.client.get(BASE + f"/{kind}/unknown"), 404, code="record_not_found")
        for tag in (None, '"1"', '"999"'):
            headers = {} if tag is None else {"If-Match": tag}
            for parent in (collection["id"], "unknown"):
                case_path = BASE + f"/collections/{parent}/cases/unknown"
                self.check(self.client.delete(case_path, headers=headers), 404, code="record_not_found")
                self.check(self.client.put(case_path, json={}, headers=headers), 404, code="record_not_found")
            self.check(self.client.post(BASE + "/collections/unknown/cases", json={}, headers=headers),
                       404, code="record_not_found")
        self.assertEqual(self.client.get(path).json["collection"], collection)

    def test_collection_deletion_removes_every_case_and_releases_names(self):
        collection = self.collection()
        for name in ("one", "two", "three"):
            collection = self.add_case(collection, name)
        path = BASE + "/collections/" + collection["id"]
        self.check(self.client.delete(path, headers={"If-Match": '"4"'}), 204)
        self.check(self.client.get(path), 404, code="record_not_found")
        for test_case in collection["cases"]:
            case_path = path + "/cases/" + test_case["id"]
            self.check(self.client.delete(case_path, headers={"If-Match": '"4"'}), 404, code="record_not_found")
        self.assertEqual(self.client.get(BASE + "/collections").json, {"items": [], "next_cursor": None})
        replacement = self.collection()
        self.assertNotEqual(replacement["id"], collection["id"])
        self.assertEqual(replacement["cases"], [])
        self.add_case(replacement, "one")

    def test_concurrent_case_updates_exactly_one_succeeds(self):
        collection = self.add_case(self.collection())
        path = BASE + f'/collections/{collection["id"]}'
        case_id = collection["cases"][0]["id"]
        barrier = Barrier(2)

        def update(name):
            client = self.app.test_client()
            barrier.wait(timeout=5)
            return client.put(path + "/cases/" + case_id, headers={"If-Match": '"2"'},
                              json={"name": name, "source": name, "expected": {"kind": "value", "value": name}})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(update, ("writer-a", "writer-b")))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        winner = next(response for response in responses if response.status_code == 200)
        loser = next(response for response in responses if response.status_code == 409)
        saved = self.check(self.client.get(path), 200)["collection"]
        self.assertEqual(winner.json["collection"], saved)
        self.assertEqual(saved["revision"], 3)
        self.assertEqual(saved["cases"][0]["id"], case_id)
        self.assertEqual(len(saved["cases"]), 1)
        self.check(loser, 409, code="revision_conflict")
        self.assertEqual(loser.json["error"]["current_revision"], 3)

    def test_independent_database_has_no_records_or_old_cursors(self):
        program = self.program("one")
        self.program("two")
        collection = self.add_case(self.collection())
        cursor = self.client.get(BASE + "/programs?limit=1").json["next_cursor"]
        fresh = self.fresh_client()
        for kind, record in (("programs", program), ("collections", collection)):
            self.assertEqual(self.check(fresh.get(BASE + "/" + kind), 200), {"items": [], "next_cursor": None})
            self.check(fresh.get(BASE + f'/{kind}/{record["id"]}'), 404, code="record_not_found")
        self.check(fresh.get(BASE + "/programs?cursor=" + cursor), 400, code="invalid_request")
        # Starting another service does not affect a still-running one.
        self.assertEqual(self.client.get(BASE + "/collections/" + collection["id"]).json["collection"], collection)

    def test_retained_assign09_response_schema_is_valid(self):
        Draft202012Validator.check_schema(SCHEMA)
        # Response shapes are validated by check() in the HTTP cases. The
        # extended authentication examples have their own contract checker.

    def test_malformed_json_and_media_types_on_every_write_route(self):
        program = self.program()
        collection = self.add_case(self.collection())
        program_path = BASE + "/programs/" + program["id"]
        collection_path = BASE + "/collections/" + collection["id"]
        for method, path in (
            ("POST", BASE + "/programs"), ("PUT", program_path),
            ("POST", BASE + "/collections"), ("PUT", collection_path),
            ("POST", collection_path + "/cases"),
            ("PUT", collection_path + "/cases/" + collection["cases"][0]["id"]),
        ):
            for raw, media, status, code in (
                (b"{", "application/json", 400, "invalid_request"),
                (b"{}", "text/plain", 415, "unsupported_media_type"),
                (b"{}", None, 415, "unsupported_media_type"),
            ):
                with self.subTest(method=method, path=path, media=media):
                    self.check(self.client.open(path, method=method, data=raw, content_type=media,
                                                headers={"If-Match": '"2"'}), status, code=code)
        self.assertEqual(self.client.get(program_path).json["program"], program)
        self.assertEqual(self.client.get(collection_path).json["collection"], collection)


if __name__ == "__main__":
    unittest.main()
