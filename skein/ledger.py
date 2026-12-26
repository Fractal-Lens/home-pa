"""The record: every turn and every change, saved in order and never edited.

What the app knows is this ledger, replayed. It's append-only and hash-chained:
- Storage is SQLite (`SQLiteLedger` with append-only triggers); the `LedgerStore`
  protocol remains as the storage seam if the backend ever changes.
- Records explicit `hash_recipe` metadata (`canon`, `ledger`, `spec`) on entries so
  canonicalizer/hash version migrations raise `LedgerVersionMismatchError` rather
  than false-positive `LedgerTamperError`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Protocol, TypeVar

from skein.canon import HASH_METHOD
from skein.errors import SKEIN_SPEC_VERSION, SkeinIntegrityError
from skein.layers import LAYER_P0, LAYER_P1, LAYER_P2, LAYER_P3
from skein.raw_pile import (
    RAW_PILE_SCHEMA_SQL,
    extract_raw_ref as _extract_raw_ref,
    fingerprint as _raw_fingerprint,
)

GENESIS_HASH = "sha256:genesis"
LEDGER_HASH_METHOD = "sha256:ledger-v1"

# Maps the primary frozen layer owned by each event type (layer rule 2).
EVENT_LAYER_AUTHORITY: dict[str, str] = {
    "harness_release": LAYER_P0,
    "cartridge_release": LAYER_P1,
    "milestone": LAYER_P2,
    "scene_change": LAYER_P3,
}

# A cartridge release can update cartridge-authored content across P1, P2
# (unlocked gated regions), and P3 (timetable bands), while leaving P0 locked.
_EVENT_AUTHORIZED_LAYERS: dict[str, frozenset[str]] = {
    "harness_release": frozenset({LAYER_P0}),
    "cartridge_release": frozenset({LAYER_P1, LAYER_P2, LAYER_P3}),
    "milestone": frozenset({LAYER_P2}),
    "scene_change": frozenset({LAYER_P3}),
}

S = TypeVar("S")


def default_hash_recipe() -> dict[str, str]:
    return {
        "canon": HASH_METHOD,
        "ledger": LEDGER_HASH_METHOD,
        "spec": SKEIN_SPEC_VERSION,
    }


class LedgerTamperError(SkeinIntegrityError):
    """Raised when hash-chain verification detects corruption, a sequence gap, or a broken link."""


class LedgerVersionMismatchError(SkeinIntegrityError):
    """Raised when a ledger entry uses an unsupported hash or canonicalizer recipe."""


@dataclass(frozen=True)
class LedgerEntry:
    """One immutable entry in the event ledger."""

    session_id: str
    seq: int
    chronos_ts: str
    event_type: str
    payload: dict[str, Any]
    prev_hash: str
    entry_hash: str
    layer_fingerprints: dict[str, str]
    hash_recipe: dict[str, str] = field(default_factory=default_hash_recipe)


class LedgerStore(Protocol):
    """Storage seam for the event ledger (backed by SQLite)."""

    def append(
        self,
        session_id: str,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        chronos_ts: str | None = None,
        layer_fingerprints: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> LedgerEntry: ...

    def append_batch(
        self,
        session_id: str,
        events: Sequence[tuple[str, Mapping[str, Any], Mapping[str, str] | None]],
        *,
        chronos_ts: str | None = None,
        idempotency_key: str | None = None,
        raw_items: Mapping[str, str] | None = None,
    ) -> list[LedgerEntry]: ...

    def read_all(self, session_id: str) -> list[LedgerEntry]: ...

    def read_raw(self, fingerprints: Sequence[str]) -> dict[str, str]: ...

    def head(self, session_id: str) -> LedgerEntry | None: ...


def _canonical_json(obj: Mapping[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def compute_entry_hash(
    *,
    session_id: str,
    seq: int,
    chronos_ts: str,
    event_type: str,
    payload: Mapping[str, Any],
    prev_hash: str,
    layer_fingerprints: Mapping[str, str],
    hash_recipe: Mapping[str, str] | None = None,
) -> str:
    """Deterministically compute the unkeyed SHA-256 chain hash for a ledger entry.

    Catches accidental corruption or in-place edits; does not prevent full chain
    recomputation or tail truncation by someone with direct database access.
    """
    recipe = dict(hash_recipe) if hash_recipe is not None else default_hash_recipe()
    material = _canonical_json(
        {
            "session_id": session_id,
            "seq": seq,
            "chronos_ts": chronos_ts,
            "event_type": event_type,
            "payload": dict(payload),
            "prev_hash": prev_hash,
            "layer_fingerprints": dict(layer_fingerprints),
            "hash_recipe": recipe,
        }
    ).encode("utf-8")
    return f"{LEDGER_HASH_METHOD}:{hashlib.sha256(material).hexdigest()}"


def verify_chain(entries: Sequence[LedgerEntry]) -> None:
    """Verify hash-recipe version, sequence continuity, and SHA-256 chain links (catches corruption)."""
    ordered = sorted(entries, key=lambda item: item.seq)
    expected_prev = GENESIS_HASH
    for expected_seq, entry in enumerate(ordered, start=1):
        if entry.seq != expected_seq:
            raise LedgerTamperError(
                f"Ledger sequence gap at seq {entry.seq} (expected {expected_seq})"
            )

        ledger_recipe = entry.hash_recipe.get("ledger", "")
        canon_recipe = entry.hash_recipe.get("canon", "")
        if ledger_recipe != LEDGER_HASH_METHOD or not entry.entry_hash.startswith(
            f"{LEDGER_HASH_METHOD}:"
        ):
            raise LedgerVersionMismatchError(
                f"Unsupported ledger hash recipe at seq {entry.seq}: "
                f"{ledger_recipe or entry.entry_hash!r} (expected {LEDGER_HASH_METHOD!r})"
            )
        if canon_recipe != HASH_METHOD:
            raise LedgerVersionMismatchError(
                f"Unsupported canonicalizer recipe at seq {entry.seq}: "
                f"{canon_recipe!r} (expected {HASH_METHOD!r})"
            )

        if entry.prev_hash != expected_prev:
            raise LedgerTamperError(
                f"Ledger prev_hash mismatch at seq {entry.seq}: "
                f"expected {expected_prev}, got {entry.prev_hash}"
            )
        recomputed = compute_entry_hash(
            session_id=entry.session_id,
            seq=entry.seq,
            chronos_ts=entry.chronos_ts,
            event_type=entry.event_type,
            payload=entry.payload,
            prev_hash=entry.prev_hash,
            layer_fingerprints=entry.layer_fingerprints,
            hash_recipe=entry.hash_recipe,
        )
        if entry.entry_hash != recomputed:
            raise LedgerTamperError(
                f"Ledger hash mismatch at seq {entry.seq}: "
                f"stored {entry.entry_hash} != recomputed {recomputed}"
            )
        expected_prev = entry.entry_hash


def replay(
    entries: Sequence[LedgerEntry],
    reducer: Callable[[S, LedgerEntry], S],
    initial: S,
) -> S:
    """Verify the ledger hash chain and fold entries in strict `seq` order."""
    ordered = sorted(entries, key=lambda item: item.seq)
    verify_chain(ordered)
    state = initial
    for entry in ordered:
        state = reducer(state, entry)
    return state


def authorized_layers_from_events(entries: Sequence[LedgerEntry]) -> frozenset[str]:
    """Return the set of frozen layers authorized to change by the given logged events."""
    authorized: set[str] = set()
    for entry in entries:
        layers = _EVENT_AUTHORIZED_LAYERS.get(entry.event_type)
        if layers:
            authorized.update(layers)
    return frozenset(authorized)


class SQLiteLedger:
    """Local SQLite implementation of `LedgerStore` with append-only triggers."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = str(db_path)
        self._conn = sqlite3.connect(self._db_path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @property
    def db_path(self) -> str:
        """Return the configured SQLite database path (or ':memory:')."""
        return self._db_path

    def _init_schema(self) -> None:
        self._conn.execute("PRAGMA secure_delete=ON")
        if self._db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ledger_entries (
                session_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                chronos_ts TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL,
                fingerprints_json TEXT NOT NULL,
                recipe_json TEXT NOT NULL,
                PRIMARY KEY (session_id, seq)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ledger_no_update
            BEFORE UPDATE ON ledger_entries
            BEGIN
                SELECT RAISE(ABORT, 'ledger is append-only');
            END
            """
        )
        self._conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ledger_no_delete
            BEFORE DELETE ON ledger_entries
            BEGIN
                SELECT RAISE(ABORT, 'ledger is append-only');
            END
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ledger_idempotency (
                session_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                seq INTEGER NOT NULL,
                PRIMARY KEY (session_id, idempotency_key)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_idem_no_update
            BEFORE UPDATE ON ledger_idempotency
            BEGIN
                SELECT RAISE(ABORT, 'ledger is append-only');
            END
            """
        )
        self._conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_idem_no_delete
            BEFORE DELETE ON ledger_idempotency
            BEGIN
                SELECT RAISE(ABORT, 'ledger is append-only');
            END
            """
        )
        self._conn.execute(RAW_PILE_SCHEMA_SQL)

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
        ts = chronos_ts or _utc_now_iso()
        idem = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
        payload_dict = dict(payload)
        fps_dict = dict(layer_fingerprints) if layer_fingerprints else {}
        recipe_dict = default_hash_recipe()
        payload_json = _canonical_json(payload_dict)
        fps_json = _canonical_json(fps_dict)
        recipe_json = _canonical_json(recipe_dict)

        self._conn.execute("BEGIN IMMEDIATE")
        try:
            if idem is not None:
                idem_row = self._conn.execute(
                    """
                    SELECT seq
                    FROM ledger_idempotency
                    WHERE session_id = ? AND idempotency_key = ?
                    LIMIT 1
                    """,
                    (session_id, idem),
                ).fetchone()
                if idem_row is not None:
                    existing_row = self._conn.execute(
                        """
                        SELECT session_id, seq, chronos_ts, event_type,
                               payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
                        FROM ledger_entries
                        WHERE session_id = ? AND seq = ?
                        LIMIT 1
                        """,
                        (session_id, int(idem_row["seq"])),
                    ).fetchone()
                    self._conn.execute("COMMIT")
                    if existing_row is not None:
                        return self._row_to_entry(existing_row)

            row = self._conn.execute(
                """
                SELECT seq, entry_hash
                FROM ledger_entries
                WHERE session_id = ?
                ORDER BY seq DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()

            if row is None:
                next_seq = 1
                prev_hash = GENESIS_HASH
            else:
                next_seq = int(row["seq"]) + 1
                prev_hash = str(row["entry_hash"])

            entry_hash = compute_entry_hash(
                session_id=session_id,
                seq=next_seq,
                chronos_ts=ts,
                event_type=event_type,
                payload=payload_dict,
                prev_hash=prev_hash,
                layer_fingerprints=fps_dict,
                hash_recipe=recipe_dict,
            )

            self._conn.execute(
                """
                INSERT INTO ledger_entries (
                    session_id, seq, chronos_ts, event_type,
                    payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    next_seq,
                    ts,
                    event_type,
                    payload_json,
                    prev_hash,
                    entry_hash,
                    fps_json,
                    recipe_json,
                ),
            )
            if idem is not None:
                self._conn.execute(
                    """
                    INSERT INTO ledger_idempotency (session_id, idempotency_key, seq)
                    VALUES (?, ?, ?)
                    """,
                    (session_id, idem, next_seq),
                )
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

        return LedgerEntry(
            session_id=session_id,
            seq=next_seq,
            chronos_ts=ts,
            event_type=event_type,
            payload=payload_dict,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            layer_fingerprints=fps_dict,
            hash_recipe=recipe_dict,
        )

    def append_batch(
        self,
        session_id: str,
        events: Sequence[tuple[str, Mapping[str, Any], Mapping[str, str] | None]],
        *,
        chronos_ts: str | None = None,
        idempotency_key: str | None = None,
        raw_items: Mapping[str, str] | None = None,
    ) -> list[LedgerEntry]:
        """Atomically append raw_pile rows and a batch of events in one SQLite transaction."""
        if not events:
            return []

        ts = chronos_ts or _utc_now_iso()
        idem = (
            idempotency_key.strip()
            if isinstance(idempotency_key, str) and idempotency_key.strip()
            else None
        )
        recipe_dict = default_hash_recipe()
        recipe_json = _canonical_json(recipe_dict)

        raw_list: list[tuple[str, str]] = []
        if raw_items:
            for fp, content in raw_items.items():
                actual = _raw_fingerprint(content)
                if actual != fp:
                    raise ValueError(
                        f"raw_items fingerprint mismatch: expected {fp!r}, computed {actual!r}"
                    )
                raw_list.append((fp, content))

        prepared: list[tuple[str, dict[str, Any], dict[str, str], str, str]] = []
        for event_type, payload, layer_fingerprints in events:
            payload_dict = dict(payload)
            fps_dict = dict(layer_fingerprints) if layer_fingerprints else {}
            prepared.append(
                (
                    event_type,
                    payload_dict,
                    fps_dict,
                    _canonical_json(payload_dict),
                    _canonical_json(fps_dict),
                )
            )

        created: list[LedgerEntry] = []
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            if idem is not None:
                idem_row = self._conn.execute(
                    """
                    SELECT seq
                    FROM ledger_idempotency
                    WHERE session_id = ? AND idempotency_key = ?
                    LIMIT 1
                    """,
                    (session_id, idem),
                ).fetchone()
                if idem_row is not None:
                    existing_row = self._conn.execute(
                        """
                        SELECT session_id, seq, chronos_ts, event_type,
                               payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
                        FROM ledger_entries
                        WHERE session_id = ? AND seq = ?
                        LIMIT 1
                        """,
                        (session_id, int(idem_row["seq"])),
                    ).fetchone()
                    self._conn.execute("COMMIT")
                    if existing_row is not None:
                        return [self._row_to_entry(existing_row)]

            for fp, content in raw_list:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO raw_pile (fingerprint, content, first_seen_ts)
                    VALUES (?, ?, ?)
                    """,
                    (fp, content, ts),
                )

            row = self._conn.execute(
                """
                SELECT seq, entry_hash
                FROM ledger_entries
                WHERE session_id = ?
                ORDER BY seq DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()

            if row is None:
                next_seq = 1
                prev_hash = GENESIS_HASH
            else:
                next_seq = int(row["seq"]) + 1
                prev_hash = str(row["entry_hash"])

            for event_type, payload_dict, fps_dict, payload_json, fps_json in prepared:
                entry_hash = compute_entry_hash(
                    session_id=session_id,
                    seq=next_seq,
                    chronos_ts=ts,
                    event_type=event_type,
                    payload=payload_dict,
                    prev_hash=prev_hash,
                    layer_fingerprints=fps_dict,
                    hash_recipe=recipe_dict,
                )
                self._conn.execute(
                    """
                    INSERT INTO ledger_entries (
                        session_id, seq, chronos_ts, event_type,
                        payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        next_seq,
                        ts,
                        event_type,
                        payload_json,
                        prev_hash,
                        entry_hash,
                        fps_json,
                        recipe_json,
                    ),
                )
                created.append(
                    LedgerEntry(
                        session_id=session_id,
                        seq=next_seq,
                        chronos_ts=ts,
                        event_type=event_type,
                        payload=payload_dict,
                        prev_hash=prev_hash,
                        entry_hash=entry_hash,
                        layer_fingerprints=fps_dict,
                        hash_recipe=dict(recipe_dict),
                    )
                )
                prev_hash = entry_hash
                next_seq += 1

            if idem is not None and created:
                self._conn.execute(
                    """
                    INSERT INTO ledger_idempotency (session_id, idempotency_key, seq)
                    VALUES (?, ?, ?)
                    """,
                    (session_id, idem, created[-1].seq),
                )
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

        return created

    def _row_to_entry(self, row: sqlite3.Row) -> LedgerEntry:
        return LedgerEntry(
            session_id=str(row["session_id"]),
            seq=int(row["seq"]),
            chronos_ts=str(row["chronos_ts"]),
            event_type=str(row["event_type"]),
            payload=json.loads(str(row["payload_json"])),
            prev_hash=str(row["prev_hash"]),
            entry_hash=str(row["entry_hash"]),
            layer_fingerprints=json.loads(str(row["fingerprints_json"])),
            hash_recipe=json.loads(str(row["recipe_json"])),
        )

    def read_all(self, session_id: str) -> list[LedgerEntry]:
        rows = self._conn.execute(
            """
            SELECT session_id, seq, chronos_ts, event_type,
                   payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
            FROM ledger_entries
            WHERE session_id = ?
            ORDER BY seq ASC
            """,
            (session_id,),
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def read_raw(self, fingerprints: Sequence[str]) -> dict[str, str]:
        """Load raw_pile rows matching `fingerprints` (missing fingerprints are omitted)."""
        unique = list(dict.fromkeys(fp for fp in fingerprints if isinstance(fp, str) and fp))
        if not unique:
            return {}
        found: dict[str, str] = {}
        chunk_size = 500
        for start in range(0, len(unique), chunk_size):
            chunk = unique[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT fingerprint, content FROM raw_pile WHERE fingerprint IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                found[str(row["fingerprint"])] = str(row["content"])
        return found

    def list_sessions(self) -> list[str]:
        """Return all distinct session IDs currently stored in `ledger_entries`."""
        rows = self._conn.execute(
            "SELECT DISTINCT session_id FROM ledger_entries ORDER BY session_id ASC"
        ).fetchall()
        return [str(r["session_id"]) for r in rows]

    def _has_live_raw_references(self, fp: str) -> bool:
        """Return True if any non-tombstoned entry in any session still references `fp`."""
        rows = self._conn.execute(
            """
            SELECT session_id, seq, event_type, payload_json
            FROM ledger_entries
            WHERE event_type IN ('turn_committed', 'tool_call', 'raw_removed')
              AND instr(payload_json, ?) > 0
            ORDER BY session_id ASC, seq ASC
            """,
            (fp,),
        ).fetchall()

        by_session: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
        for r in rows:
            sid = str(r["session_id"])
            by_session.setdefault(sid, []).append(
                (int(r["seq"]), str(r["event_type"]), json.loads(str(r["payload_json"])))
            )

        for sid_rows in by_session.values():
            dead_targeted: set[int] = set()
            max_session_tomb_seq = 0
            for seq, etype, payload in sid_rows:
                if etype != "raw_removed" or payload.get("fingerprint") != fp:
                    continue
                raw_seq = payload.get("entry_seq")
                if isinstance(raw_seq, int) and not isinstance(raw_seq, bool):
                    dead_targeted.add(raw_seq)
                elif seq > max_session_tomb_seq:
                    max_session_tomb_seq = seq

            for seq, etype, payload in sid_rows:
                if etype == "turn_committed":
                    fields = ("player_input", "emission")
                elif etype == "tool_call":
                    fields = ("inputs", "result")
                else:
                    continue
                if seq in dead_targeted or seq < max_session_tomb_seq:
                    continue
                for field_name in fields:
                    if _extract_raw_ref(payload.get(field_name)) == fp:
                        return True
        return False

    def remove_raw(
        self,
        session_id: str,
        fingerprint: str,
        reason: str = "",
        *,
        entry_seq: int | None = None,
        chronos_ts: str | None = None,
    ) -> LedgerEntry:
        """Atomically append a `raw_removed` tombstone and delete `raw_pile` only if no live refs remain."""
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id must be a non-empty string")
        if not isinstance(fingerprint, str) or not fingerprint.strip():
            raise ValueError("fingerprint must be a non-empty string")
        if entry_seq is not None and (
            not isinstance(entry_seq, int) or isinstance(entry_seq, bool) or entry_seq < 1
        ):
            raise ValueError("entry_seq must be a positive integer")

        ts = chronos_ts or _utc_now_iso()
        payload_dict: dict[str, Any] = {
            "fingerprint": fingerprint,
            "reason": str(reason),
        }
        if entry_seq is not None:
            payload_dict["entry_seq"] = entry_seq
        fps_dict: dict[str, str] = {}
        recipe_dict = default_hash_recipe()
        payload_json = _canonical_json(payload_dict)
        fps_json = _canonical_json(fps_dict)
        recipe_json = _canonical_json(recipe_dict)

        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                """
                SELECT seq, entry_hash
                FROM ledger_entries
                WHERE session_id = ?
                ORDER BY seq DESC
                LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            if row is None:
                next_seq = 1
                prev_hash = GENESIS_HASH
            else:
                next_seq = int(row["seq"]) + 1
                prev_hash = str(row["entry_hash"])

            entry_hash = compute_entry_hash(
                session_id=session_id,
                seq=next_seq,
                chronos_ts=ts,
                event_type="raw_removed",
                payload=payload_dict,
                prev_hash=prev_hash,
                layer_fingerprints=fps_dict,
                hash_recipe=recipe_dict,
            )
            self._conn.execute(
                """
                INSERT INTO ledger_entries (
                    session_id, seq, chronos_ts, event_type,
                    payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    next_seq,
                    ts,
                    "raw_removed",
                    payload_json,
                    prev_hash,
                    entry_hash,
                    fps_json,
                    recipe_json,
                ),
            )
            if not self._has_live_raw_references(fingerprint):
                self._conn.execute(
                    "DELETE FROM raw_pile WHERE fingerprint = ?",
                    (fingerprint,),
                )
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

        return LedgerEntry(
            session_id=session_id,
            seq=next_seq,
            chronos_ts=ts,
            event_type="raw_removed",
            payload=payload_dict,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            layer_fingerprints=fps_dict,
            hash_recipe=recipe_dict,
        )

    def head(self, session_id: str) -> LedgerEntry | None:
        row = self._conn.execute(
            """
            SELECT session_id, seq, chronos_ts, event_type,
                   payload_json, prev_hash, entry_hash, fingerprints_json, recipe_json
            FROM ledger_entries
            WHERE session_id = ?
            ORDER BY seq DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def checkpoint_truncate(self) -> bool:
        """Checkpoint and truncate the WAL file; return True when not blocked (busy == 0)."""
        row = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return row is not None and int(row[0]) == 0

    def close(self) -> None:
        self._conn.close()
