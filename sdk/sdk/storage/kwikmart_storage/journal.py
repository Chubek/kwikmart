"""Tenant-bound transactional KV and outbox for a trusted local host."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import Any, Protocol

from . import CapabilityError, Conflict, Record, StorageError, _identifier, _loads, _payload
from ._journal_contract import CAPABILITY, MAX_SQLITE_INT, Event, OperationConflict, Receipt
from ._journal_sqlite import SQLiteJournalProvider

__all__ = [
    "CAPABILITY", "MAX_SQLITE_INT", "CapabilityError", "Conflict", "Event",
    "Journal", "OperationConflict", "Receipt", "Record", "SQLiteJournalProvider",
    "StorageError",
]


class _JournalProvider(Protocol):
    """Trusted provider seam; payloads are canonical JSON text."""

    @property
    def capabilities(self) -> Collection[str]: ...

    def commit(self, tenant: str, operation_id: str, key: str, expected: int,
               payload: str, topic: str, event_payload: str) -> Receipt: ...

    def read(self, tenant: str, key: str) -> tuple[int, str] | None: ...

    def scan(self, tenant: str, after: int, limit: int
             ) -> Iterable[tuple[int, str, str, str, str]]: ...


def _checked_int(value: int, *, name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} through {maximum}")
    return value


class Journal:
    """Strong reads and atomic puts for one host-selected tenant.

    The caller owns the provider and its lifetime.
    """

    def __init__(self, provider: _JournalProvider, *, tenant: str):
        capabilities = getattr(provider, "capabilities", None)
        if (not isinstance(capabilities, Collection)
                or isinstance(capabilities, (str, bytes))
                or CAPABILITY not in capabilities):
            raise CapabilityError(f"provider does not implement {CAPABILITY}")
        self._tenant = _identifier(tenant)
        self._provider = provider

    def put(self, key: str, value: Any, *, expected: int, operation_id: str,
            topic: str, event: Any) -> Receipt:
        """Commit the record and one event; zero requires the key to be absent.

        After a failure with unknown outcome, retry the same canonical command
        and operation ID to recover its receipt if it committed.
        """
        key = _identifier(key)
        operation_id = _identifier(operation_id)
        topic = _identifier(topic)
        expected = _checked_int(expected, name="expected", minimum=0, maximum=MAX_SQLITE_INT)
        return self._provider.commit(self._tenant, operation_id, key, expected,
                                     _payload(value), topic, _payload(event))

    def get(self, key: str) -> Record | None:
        """Read the current record with a detached JSON value."""
        key = _identifier(key)
        row = self._provider.read(self._tenant, key)
        if row is None:
            return None
        revision, payload = row
        return Record(key, revision, _loads(payload))

    def events(self, *, after: int = 0, limit: int = 100) -> tuple[Event, ...]:
        """Read the tenant's next events in sequence order, excluding the cursor."""
        after = _checked_int(after, name="after", minimum=0, maximum=MAX_SQLITE_INT)
        limit = _checked_int(limit, name="limit", minimum=1, maximum=1000)
        return tuple(Event(sequence, operation_id, key, topic, _loads(payload))
                     for sequence, operation_id, key, topic, payload
                     in self._provider.scan(self._tenant, after, limit))
