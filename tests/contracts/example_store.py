"""A small store that isn't SQLite: the whole record in one JSON file.

It shows that the store contract fits more than SQLite, and it's a starting point for a
connector of your own. Don't run the app on it. It rewrites the whole file on every
change, a power cut in the middle would lose the record, and its lock only covers one
running program.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any

from skein.ledger import GENESIS_HASH, LedgerEntry, compute_entry_hash, default_hash_recipe
from skein.raw_pile import collect_raw_refs, fingerprint

_LOCKS: dict[Path, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()

Event = tuple[str, Mapping[str, Any], Mapping[str, str] | None]


class JsonFileStore:
    """A `LedgerStore`, plus the four methods the app and `forget.py` also use."""

    def __init__(self, path: Path) -> None:
        self._path = path.resolve()
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(self._path, threading.RLock())

    def _load(self) -> dict[str, Any]:
        with self._lock:
            if not self._path.exists():
                return {"entries": {}, "message_ids": {}, "texts": {}}
            return json.loads(self._path.read_text(encoding="utf-8"))

    @contextmanager
    def _change(self) -> Iterator[dict[str, Any]]:
        """Load the record, let the caller change it, and save all of the change or none."""
        with self._lock:
            record = self._load()
            yield record  # an error in the caller's block skips the save below
            self._path.write_text(json.dumps(record), encoding="utf-8")

    def append(
        self,
        session_id: str,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        chronos_ts: str | None = None,
        layer_fingerprints: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> LedgerEntry:
        event = (event_type, payload, layer_fingerprints)
        return self.append_batch(
            session_id, [event], chronos_ts=chronos_ts, idempotency_key=idempotency_key
        )[-1]

    def append_batch(
        self,
        session_id: str,
        events: Sequence[Event],
        *,
        chronos_ts: str | None = None,
        idempotency_key: str | None = None,
        raw_items: Mapping[str, str] | None = None,
    ) -> list[LedgerEntry]:
        if not events:
            return []
        for key, text in (raw_items or {}).items():
            if fingerprint(text) != key:
                raise ValueError("a text doesn't match its fingerprint")
        with self._change() as record:
            message_ids = record["message_ids"].setdefault(session_id, {})
            if idempotency_key in message_ids:
                return [self.read_all(session_id)[message_ids[idempotency_key] - 1]]
            record["texts"].update(raw_items or {})
            now = chronos_ts or datetime.now(timezone.utc).isoformat()
            chain = record["entries"].setdefault(session_id, [])
            added = [_add(chain, session_id, now, event) for event in events]
            if idempotency_key:
                message_ids[idempotency_key] = added[-1].seq
            return added

    def read_all(self, session_id: str) -> list[LedgerEntry]:
        return [LedgerEntry(**row) for row in self._load()["entries"].get(session_id, [])]

    def read_raw(self, fingerprints: Sequence[str]) -> dict[str, str]:
        texts = self._load()["texts"]
        return {key: texts[key] for key in fingerprints if key in texts}

    def head(self, session_id: str) -> LedgerEntry | None:
        entries = self.read_all(session_id)
        return entries[-1] if entries else None

    def list_sessions(self) -> list[str]:
        return sorted(self._load()["entries"])

    def remove_raw(
        self,
        session_id: str,
        fingerprint: str,
        reason: str = "",
        *,
        entry_seq: int | None = None,
        chronos_ts: str | None = None,
    ) -> LedgerEntry:
        payload: dict[str, Any] = {"fingerprint": fingerprint, "reason": reason}
        if entry_seq is not None:
            payload["entry_seq"] = entry_seq
        with self._change() as record:
            now = chronos_ts or datetime.now(timezone.utc).isoformat()
            chain = record["entries"].setdefault(session_id, [])
            mark = _add(chain, session_id, now, ("raw_removed", payload, None))
            still_used = any(
                fingerprint in collect_raw_refs([LedgerEntry(**row) for row in rows])
                for rows in record["entries"].values()
            )
            if not still_used:
                record["texts"].pop(fingerprint, None)
            return mark

    def checkpoint_truncate(self) -> bool:
        return True  # every change already rewrites the whole file

    def close(self) -> None:
        pass


def _add(chain: list[dict[str, Any]], session_id: str, now: str, event: Event) -> LedgerEntry:
    """Add one linked entry to the end of `chain` and return it."""
    event_type, payload, layer_fingerprints = event
    fields: dict[str, Any] = {
        "session_id": session_id,
        "seq": len(chain) + 1,
        "chronos_ts": now,
        "event_type": event_type,
        "payload": json.loads(json.dumps(dict(payload))),
        "prev_hash": chain[-1]["entry_hash"] if chain else GENESIS_HASH,
        "layer_fingerprints": dict(layer_fingerprints or {}),
        "hash_recipe": default_hash_recipe(),
    }
    entry = LedgerEntry(**fields, entry_hash=compute_entry_hash(**fields))
    chain.append(asdict(entry))
    return entry
