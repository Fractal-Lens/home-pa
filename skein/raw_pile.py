"""Content-addressed raw text pile for removable payloads with an unbroken ledger chain.

Implements ADR / Decision 7A (Promise P27):
- Large/sensitive user text (`turn_committed` `player_input`/`emission`, and
  `tool_call` `inputs`/`result` serialized as canonical JSON) lives in the
  content-addressed `raw_pile` table keyed by `"sha256:raw-v1:<hex>"`.
- `ledger_entries` stays strictly append-only and stores `{"$raw": "<fp>"}`
  references so the SHA-256 hash chain never breaks when a raw row is deleted.
- On read, `verify_chain` runs strictly on the stored entries (references
  included), and hydrated copies are built afterward while verifying every
  fetched raw row against its fingerprint. Missing rows become `"[removed]"`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from skein.errors import SkeinIntegrityError

if TYPE_CHECKING:
    from skein.ledger import LedgerEntry

RAW_HASH_METHOD = "sha256:raw-v1"
RAW_REF_KEY = "$raw"
REMOVED_TEXT = "[removed]"

RAW_PILE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS raw_pile (
    fingerprint TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    first_seen_ts TEXT NOT NULL
)
"""

_TURN_RAW_FIELDS: tuple[str, ...] = ("player_input", "emission")
_TOOL_RAW_FIELDS: tuple[str, ...] = ("inputs", "result")


def fingerprint(text: str) -> str:
    """Return the content-addressed fingerprint `"sha256:raw-v1:<hex>"` for UTF-8 `text`."""
    if not isinstance(text, str):
        raise TypeError(f"fingerprint expects str, got {type(text).__name__}")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return f"{RAW_HASH_METHOD}:{digest}"


def canonical_raw_json(value: Any) -> str:
    """Serialize structured tool payloads deterministically (sort_keys, compact separators)."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def make_raw_ref(fp: str) -> dict[str, str]:
    """Build a ledger payload reference object pointing at a `raw_pile` row."""
    return {RAW_REF_KEY: fp}


def extract_raw_ref(value: Any) -> str | None:
    """Return the fingerprint string if `value` is a `{"$raw": "<fp>"}` ref, else None."""
    if isinstance(value, Mapping) and len(value) == 1 and RAW_REF_KEY in value:
        raw_fp = value[RAW_REF_KEY]
        if isinstance(raw_fp, str):
            return raw_fp
    return None


def externalize_payload(
    event_type: str,
    payload: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Replace eligible payload fields with `{"$raw": "<fp>"}` refs and return `(payload, raw_items)`.

    - `turn_committed`: `player_input`, `emission` (stored as plain UTF-8 text).
    - `tool_call`: `inputs`, `result` (stored as canonical JSON text).
    - Other event types pass through untouched.
    """
    out = dict(payload)
    raw_items: dict[str, str] = {}

    if event_type == "turn_committed":
        for field_name in _TURN_RAW_FIELDS:
            if field_name not in out or extract_raw_ref(out[field_name]) is not None:
                continue
            val = out[field_name]
            text = val if isinstance(val, str) else str(val)
            fp = fingerprint(text)
            raw_items[fp] = text
            out[field_name] = make_raw_ref(fp)
    elif event_type == "tool_call":
        for field_name in _TOOL_RAW_FIELDS:
            if field_name not in out or extract_raw_ref(out[field_name]) is not None:
                continue
            text = canonical_raw_json(out[field_name])
            fp = fingerprint(text)
            raw_items[fp] = text
            out[field_name] = make_raw_ref(fp)

    return out, raw_items


def collect_raw_refs(entries: Sequence[LedgerEntry]) -> list[str]:
    """Return all unique `$raw` fingerprints referenced by `entries`, preserving order."""
    seen: dict[str, None] = {}
    for entry in entries:
        if entry.event_type == "turn_committed":
            fields = _TURN_RAW_FIELDS
        elif entry.event_type == "tool_call":
            fields = _TOOL_RAW_FIELDS
        else:
            continue
        for field_name in fields:
            fp = extract_raw_ref(entry.payload.get(field_name))
            if fp is not None:
                seen[fp] = None
    return list(seen)


def hydrate_entry(entry: LedgerEntry, raw_map: Mapping[str, str]) -> LedgerEntry:
    """Return a hydrated copy of `entry`, verifying every loaded raw fingerprint.

    Never pass hydrated copies to `verify_chain`: chain hashes cover stored `$raw` refs.
    Entries holding inline text from older ledgers pass through unchanged.
    """
    if entry.event_type == "turn_committed":
        new_payload = dict(entry.payload)
        changed = False
        for field_name in _TURN_RAW_FIELDS:
            fp = extract_raw_ref(new_payload.get(field_name))
            if fp is None:
                continue
            changed = True
            if fp not in raw_map:
                new_payload[field_name] = REMOVED_TEXT
                continue
            content = raw_map[fp]
            actual = fingerprint(content)
            if actual != fp:
                raise SkeinIntegrityError(
                    f"Raw pile fingerprint mismatch at seq {entry.seq} ({field_name}): "
                    f"expected {fp}, got {actual}"
                )
            new_payload[field_name] = content
        return replace(entry, payload=new_payload) if changed else entry

    if entry.event_type == "tool_call":
        new_payload = dict(entry.payload)
        changed = False
        for field_name in _TOOL_RAW_FIELDS:
            fp = extract_raw_ref(new_payload.get(field_name))
            if fp is None:
                continue
            changed = True
            if fp not in raw_map:
                new_payload[field_name] = REMOVED_TEXT
                continue
            content = raw_map[fp]
            actual = fingerprint(content)
            if actual != fp:
                raise SkeinIntegrityError(
                    f"Raw pile fingerprint mismatch at seq {entry.seq} ({field_name}): "
                    f"expected {fp}, got {actual}"
                )
            try:
                new_payload[field_name] = json.loads(content)
            except json.JSONDecodeError as exc:
                raise SkeinIntegrityError(
                    f"Raw pile JSON corrupted at seq {entry.seq} ({field_name}): {exc}"
                ) from exc
        return replace(entry, payload=new_payload) if changed else entry

    return entry


def hydrate_entries(
    entries: Sequence[LedgerEntry],
    raw_map: Mapping[str, str],
) -> list[LedgerEntry]:
    """Hydrate a sequence of stored ledger entries into copies backed by verified raw text."""
    return [hydrate_entry(entry, raw_map) for entry in entries]


def remove_raw(
    db_path: Path | str,
    session_id: str,
    fingerprint: str,
    reason: str = "",
    *,
    chronos_ts: str | None = None,
) -> LedgerEntry:
    """Atomically append a `raw_removed` tombstone and delete the `raw_pile` row."""
    from skein.ledger import SQLiteLedger

    ledger = SQLiteLedger(db_path)
    try:
        return ledger.remove_raw(
            session_id,
            fingerprint,
            reason,
            chronos_ts=chronos_ts,
        )
    finally:
        ledger.close()
