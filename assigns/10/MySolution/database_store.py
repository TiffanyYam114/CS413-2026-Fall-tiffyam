"""The Assign09 storage interface; the production adapter is owner-scoped SQLite."""

from contextlib import AbstractContextManager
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
