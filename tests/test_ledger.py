"""Locked tests for skein.ledger — Sovereign Event Log, SQLiteLedger, and replay.

Covers Skein 2.1 Part 8, Claim 1 (state is the ledger replayed; tampering caught),
and authorized layer-change extraction for the Claim 2 Tripwire.
"""

from pathlib import Path
import sqlite3

import pytest

from skein.ledger import (
    GENESIS_HASH,
    LedgerEntry,
    LedgerTamperError,
    SQLiteLedger,
    authorized_layers_from_events,
    replay,
    verify_chain,
)


def _fold_session(state: dict[str, object], entry: LedgerEntry) -> dict[str, object]:
    next_state = dict(state)
    next_state["turns"] = int(next_state.get("turns", 0))
    if entry.event_type == "note_set":
        fields = dict(next_state.get("fields", {}))  # type: ignore[arg-type]
        fields[entry.payload["name"]] = entry.payload["value"]
        next_state["fields"] = fields
    elif entry.event_type == "turn_committed":
        next_state["turns"] = int(next_state["turns"]) + 1
    elif entry.event_type == "scene_change":
        next_state["band"] = entry.payload["band"]
    return next_state


def test_append_replay_and_restart_produce_identical_state(tmp_path: Path) -> None:
    db_path = tmp_path / "skein.sqlite3"
    ledger = SQLiteLedger(db_path)

    e1 = ledger.append(
        "sess_1",
        "scene_change",
        {"band": "morning"},
        chronos_ts="2026-11-20T16:00:00Z",
    )
    e2 = ledger.append(
        "sess_1",
        "note_set",
        {"name": "preference", "value": "concise_replies"},
        chronos_ts="2026-11-20T16:01:00Z",
    )
    e3 = ledger.append(
        "sess_1",
        "turn_committed",
        {"verdict": "commit"},
        chronos_ts="2026-11-20T16:01:01Z",
        layer_fingerprints={"P0": "h0", "P1": "h1", "P2": "h2", "P3": "h3", "P4": "h4"},
    )

    assert e1.seq == 1 and e1.prev_hash == GENESIS_HASH
    assert e2.seq == 2 and e2.prev_hash == e1.entry_hash
    assert e3.seq == 3 and e3.prev_hash == e2.entry_hash

    state_before = replay(ledger.read_all("sess_1"), _fold_session, {})
    ledger.close()

    # Reopen from disk (simulated restart) and replay.
    reopened = SQLiteLedger(db_path)
    entries = reopened.read_all("sess_1")
    state_after = replay(entries, _fold_session, {})
    assert reopened.head("sess_1") == e3
    reopened.close()

    assert state_after == state_before == {
        "band": "morning",
        "fields": {"preference": "concise_replies"},
        "turns": 1,
    }


def test_sqlite_triggers_block_update_and_delete(tmp_path: Path) -> None:
    db_path = tmp_path / "append_only.sqlite3"
    ledger = SQLiteLedger(db_path)
    ledger.append("sess_1", "turn_committed", {"verdict": "ok"})
    ledger.close()

    conn = sqlite3.connect(db_path)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute(
                "UPDATE ledger_entries SET payload_json = '{}' WHERE session_id = 'sess_1'"
            )
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM ledger_entries WHERE session_id = 'sess_1'")
    finally:
        conn.close()


def test_tampering_with_past_entry_is_caught_by_verify_chain(tmp_path: Path) -> None:
    db_path = tmp_path / "tamper.sqlite3"
    ledger = SQLiteLedger(db_path)
    ledger.append("sess_1", "note_set", {"name": "preference", "value": "fahrenheit"})
    ledger.append("sess_1", "turn_committed", {"verdict": "commit"})
    ledger.close()

    # Simulate an attacker dropping the DB trigger and mutating historical row 1.
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DROP TRIGGER trg_ledger_no_update")
        conn.execute(
            "UPDATE ledger_entries SET payload_json = ? WHERE session_id = 'sess_1' AND seq = 1",
            ('{"name":"preference","value":"celsius"}',),
        )
        conn.commit()
    finally:
        conn.close()

    reopened = SQLiteLedger(db_path)
    try:
        entries = reopened.read_all("sess_1")
        with pytest.raises(LedgerTamperError, match="seq 1"):
            verify_chain(entries)
    finally:
        reopened.close()


def test_sessions_are_isolated_and_event_types_map_to_authorized_layers() -> None:
    ledger = SQLiteLedger(":memory:")
    ledger.append("sess_a", "milestone", {"unlock": "trusted_context"})
    ledger.append("sess_b", "scene_change", {"band": "evening"})

    assert len(ledger.read_all("sess_a")) == 1
    assert len(ledger.read_all("sess_b")) == 1

    assert authorized_layers_from_events(ledger.read_all("sess_a")) == frozenset({"P2"})
    assert authorized_layers_from_events(ledger.read_all("sess_b")) == frozenset({"P3"})
    ledger.close()
