"""A small replaceable store interface and its process-local implementation."""

from contextlib import AbstractContextManager
from copy import deepcopy
from threading import RLock
from typing import Protocol


class Store(Protocol):
    """Call operations inside transaction() when combining checks and changes.

    Implementations return independent copies and commit each write as a whole.
    A transaction serializes readers and writers; business validation is done
    before the one final write. No caller mutates the store's internal records.
    """

    def transaction(self) -> AbstractContextManager: ...
    def get(self, kind: str, record_id: str) -> dict | None: ...
    def all(self, kind: str) -> list[dict]: ...
    def save(self, kind: str, record: dict) -> None: ...
    def delete(self, kind: str, record_id: str) -> None: ...
    def count(self) -> int: ...


class MemoryStore:
    def __init__(self):
        self._lock = RLock()
        self._records = {"programs": {}, "collections": {}}

    def transaction(self):
        return self._lock

    def get(self, kind, record_id):
        with self._lock:
            return deepcopy(self._records[kind].get(record_id))

    def all(self, kind):
        with self._lock:
            return deepcopy(list(self._records[kind].values()))

    def save(self, kind, record):
        with self._lock:
            self._records[kind][record["id"]] = deepcopy(record)

    def delete(self, kind, record_id):
        with self._lock:
            del self._records[kind][record_id]

    def count(self):
        with self._lock:
            return (len(self._records["programs"]) + len(self._records["collections"])
                    + sum(len(record["cases"]) for record in self._records["collections"].values()))
