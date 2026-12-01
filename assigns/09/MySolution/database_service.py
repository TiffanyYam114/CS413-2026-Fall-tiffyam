"""Database rules. Source code is stored as text and is never executed here."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from secrets import token_urlsafe
from uuid import uuid4

from .database_errors import ApiError, capacity, invalid, missing
from .database_store import MemoryStore, Store
from .database_validation import (
    MAX_CASES, MAX_RECORDS, MAX_SNAPSHOTS, check_revision, validate_body,
)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass
class Snapshot:
    kind: str
    items: list
    limit: int
    tokens: dict


class DatabaseService:
    def __init__(self, store: Store | None = None):
        self.store = store if store is not None else MemoryStore()
        # All snapshot access uses the store's transaction lock as well.
        self._cursors = {}
        self._snapshot_count = 0

    def _record(self, kind, record_id):
        record = self.store.get(kind, record_id)
        if record is None:
            raise missing()
        return record

    def _unique_name(self, records, name, exclude_id=None):
        if any(record["name"] == name and record["id"] != exclude_id for record in records):
            raise ApiError(409, "duplicate_name", "name is already used in this scope.")

    def _space(self):
        if self.store.count() >= MAX_RECORDS:
            raise capacity(f"At most {MAX_RECORDS} live programs, collections, and cases are allowed.")

    @staticmethod
    def _schema(kind):
        return "ProgramInput" if kind == "programs" else "CollectionInput"

    @staticmethod
    def _touch(record):
        record["revision"] += 1
        record["updated_at"] = utc_now()

    def create(self, kind, body):
        with self.store.transaction():
            fields = validate_body(body, self._schema(kind))
            self._unique_name(self.store.all(kind), fields["name"])
            self._space()
            now = utc_now()
            record = {**fields, "id": uuid4().hex, "created_at": now,
                      "updated_at": now, "revision": 1}
            if kind == "collections":
                record["cases"] = []
            self.store.save(kind, record)
            return record

    def get(self, kind, record_id):
        with self.store.transaction():
            return self._record(kind, record_id)

    def update(self, kind, record_id, body, tag):
        with self.store.transaction():
            record = self._record(kind, record_id)
            check_revision(record, tag)
            fields = validate_body(body, self._schema(kind))
            self._unique_name(self.store.all(kind), fields["name"], record_id)
            record.update(fields)
            self._touch(record)
            self.store.save(kind, record)
            return record

    def delete(self, kind, record_id, tag):
        with self.store.transaction():
            record = self._record(kind, record_id)
            check_revision(record, tag)
            self.store.delete(kind, record_id)

    def mutate_case(self, collection_id, operation, tag, body=None, case_id=None):
        with self.store.transaction():
            collection = self._record("collections", collection_id)
            cases = collection["cases"]
            position = None
            if operation != "add":
                position = next((i for i, case in enumerate(cases) if case["id"] == case_id), None)
                if position is None:
                    raise missing()
            check_revision(collection, tag)
            if operation == "delete":
                del cases[position]
            else:
                fields = validate_body(body, "CaseInput")
                self._unique_name(cases, fields["name"], case_id)
                if operation == "add":
                    if len(cases) >= MAX_CASES:
                        raise capacity(f"cases must contain at most {MAX_CASES} entries.")
                    self._space()
                    cases.append({"id": uuid4().hex, **fields})
                else:
                    cases[position] = {"id": case_id, **fields}
            self._touch(collection)
            self.store.save("collections", collection)
            return collection

    def list(self, kind, limit=None, cursor=None):
        with self.store.transaction():
            if cursor is not None:
                entry = self._cursors.get(cursor)
                if entry is None:
                    raise invalid("cursor is unknown or belongs to a stopped service.")
                snapshot, offset = entry
                if snapshot.kind != kind:
                    raise invalid("cursor belongs to a different list route.")
                if limit is not None and limit != snapshot.limit:
                    raise invalid("limit must match the first page's page size.")
                return self._page(snapshot, offset)
            limit = 50 if limit is None else limit
            items = sorted(self.store.all(kind), key=lambda record: (record["created_at"], record["id"]))
            if len(items) <= limit:
                return {"items": items, "next_cursor": None}
            if self._snapshot_count >= MAX_SNAPSHOTS:
                raise capacity(f"At most {MAX_SNAPSHOTS} multi-page snapshots can be retained until restart.")
            snapshot = Snapshot(kind, items, limit, {})
            # Give every later page a token now, making retries deterministic.
            for offset in range(limit, len(items), limit):
                token = token_urlsafe(32)
                while token in self._cursors:
                    token = token_urlsafe(32)
                snapshot.tokens[offset] = token
                self._cursors[token] = (snapshot, offset)
            self._snapshot_count += 1
            return self._page(snapshot, 0)

    @staticmethod
    def _page(snapshot, offset):
        return {"items": deepcopy(snapshot.items[offset:offset + snapshot.limit]),
                "next_cursor": snapshot.tokens.get(offset + snapshot.limit)}
