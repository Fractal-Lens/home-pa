"""P50a: every store keeps the store contract, and every rule in it can fail.

To test a store of your own, add a line to STORES: a name, and a function that opens the
store for the folder it's given. The same folder always means the same store, and a new
folder means an empty one, so a store on a server can use the folder's name to keep them
apart. If your store needs a package or a server that isn't there, the function can call
`pytest.skip`. Then run:

    python -m pytest -q tests/contracts/test_store_contract.py

The rules are in store_contract.py. example_store.py is a small store to start from.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import json
from pathlib import Path
import time
from typing import Any

import pytest

pytest.register_assert_rewrite("store_contract")

from example_store import JsonFileStore  # noqa: E402
from store_contract import RULES  # noqa: E402

from skein.ledger import LedgerEntry, SQLiteLedger  # noqa: E402
from skein.raw_pile import collect_raw_refs  # noqa: E402

STORES: dict[str, Callable[[Path], Any]] = {
    "sqlite": lambda folder: SQLiteLedger(folder / "ledger.sqlite3"),
    "json_file": lambda folder: JsonFileStore(folder / "ledger.json"),
    # "yours": lambda folder: YourStore(...),
}


@pytest.mark.parametrize("rule", RULES)
@pytest.mark.parametrize("store", STORES)
def test_p50a_the_store_keeps_every_rule(store: str, rule: str, tmp_path: Path) -> None:
    RULES[rule](lambda: STORES[store](tmp_path), tmp_path)


# --- Stores with one fault each. Every rule above must catch at least one of them. ---


class _KeepsTheWrongTime(SQLiteLedger):
    def append(self, *event: Any, **more: Any) -> LedgerEntry:
        return super().append(*event, **{**more, "chronos_ts": "2026-01-01T00:00:00Z"})


class _DropsAccents(SQLiteLedger):
    def append(self, session_id: str, event_type: str, payload: Any, **more: Any) -> LedgerEntry:
        plain = json.dumps(payload, ensure_ascii=False).encode("ascii", "ignore").decode("ascii")
        return super().append(session_id, event_type, json.loads(plain), **more)


class _MixesPeople(SQLiteLedger):
    def read_all(self, session_id: str) -> list[LedgerEntry]:
        everyone = [SQLiteLedger.read_all(self, session) for session in self.list_sessions()]
        return [entry for entries in everyone for entry in entries]


class _StoresABatchPieceByPiece(SQLiteLedger):
    def append_batch(self, session_id: str, events: Sequence[Any], **more: Any) -> list[LedgerEntry]:
        raw_items = more.pop("raw_items", None)
        added: list[LedgerEntry] = []
        for event in events:
            added += super().append_batch(session_id, [event], raw_items=raw_items, **more)
        return added


class _ForgetsMessageIds(SQLiteLedger):
    def append_batch(self, session_id: str, events: Sequence[Any], **more: Any) -> list[LedgerEntry]:
        return super().append_batch(session_id, events, **{**more, "idempotency_key": None})


class _LosesTextInBulk(SQLiteLedger):
    def read_raw(self, fingerprints: Sequence[str]) -> dict[str, str]:
        return super().read_raw(list(fingerprints)[:999])


class _HandsOutItsOwnMemory(SQLiteLedger):
    def read_all(self, session_id: str) -> list[LedgerEntry]:
        kept = self.__dict__.setdefault("kept", {})
        for entry in super().read_all(session_id):
            kept.setdefault((session_id, entry.seq), entry)
        return [entry for (session, _), entry in sorted(kept.items()) if session == session_id]


class _KeepsForgottenText(SQLiteLedger):
    def _has_live_raw_references(self, fp: str) -> bool:
        return True


class _DeletesWhatSomeoneElseUses(SQLiteLedger):
    def remove_raw(self, session_id: str, *what: Any, **more: Any) -> LedgerEntry:
        self.checked = [session_id]
        return super().remove_raw(session_id, *what, **more)

    def _has_live_raw_references(self, fp: str) -> bool:
        return any(fp in collect_raw_refs(self.read_all(session)) for session in self.checked)


class _DeletesWhatTheSamePersonUses(_DeletesWhatSomeoneElseUses):
    def _has_live_raw_references(self, fp: str) -> bool:
        self.checked = [session for session in self.list_sessions() if session not in self.checked]
        return super()._has_live_raw_references(fp)


class _DeletesWhatAToolUses(SQLiteLedger):
    def _has_live_raw_references(self, fp: str) -> bool:
        entries = [self.read_all(session) for session in self.list_sessions()]
        return any(
            fp in collect_raw_refs([entry for entry in kept if entry.event_type != "tool_call"])
            for kept in entries
        )


class _LeavesTextOnDisk(SQLiteLedger):
    def _init_schema(self) -> None:
        super()._init_schema()
        self._conn.execute("PRAGMA secure_delete=OFF")


class _LivesInMemory(SQLiteLedger):
    def __init__(self, db_path: Path) -> None:
        super().__init__(":memory:")


class _ReadsAnOldCopy(SQLiteLedger):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self.copy = {session: super(_ReadsAnOldCopy, self).head(session) for session in self.list_sessions()}

    def head(self, session_id: str) -> LedgerEntry | None:
        return self.copy.get(session_id)


class _ReadsBeforeItLocks(JsonFileStore):
    def append(self, *event: Any, **more: Any) -> LedgerEntry:
        record = self._load()
        time.sleep(0.01)  # long enough for another writer to get in between
        self._load = lambda: record  # type: ignore[method-assign]
        try:
            return super().append(*event, **more)
        finally:
            del self._load


class _HidesToolCalls(SQLiteLedger):
    def append_batch(self, session_id: str, events: Sequence[Any], **more: Any) -> list[LedgerEntry]:
        kept = [event for event in events if event[0] != "tool_call"]
        return super().append_batch(session_id, kept, **more)


FAULTY: dict[Callable[[Path], Any], str] = {
    _KeepsTheWrongTime: "entries_form_an_unbroken_chain",
    _DropsAccents: "what_goes_in_comes_back",
    _MixesPeople: "sessions_never_mix",
    _StoresABatchPieceByPiece: "a_batch_is_all_or_nothing",
    _ForgetsMessageIds: "a_resend_is_stored_once",
    _LosesTextInBulk: "text_is_found_by_its_fingerprint",
    _HandsOutItsOwnMemory: "stored_entries_never_change",
    _KeepsForgottenText: "forgetting_deletes_the_text",
    _DeletesWhatSomeoneElseUses: "forgetting_deletes_the_text",
    _DeletesWhatTheSamePersonUses: "forgetting_deletes_the_text",
    _DeletesWhatAToolUses: "forgetting_deletes_the_text",
    _LeavesTextOnDisk: "forgetting_deletes_the_text",
    _LivesInMemory: "everything_survives_a_restart",
    _ReadsAnOldCopy: "open_copies_see_each_others_writes",
    _ReadsBeforeItLocks: "writes_at_the_same_moment_all_land",
    _HidesToolCalls: "the_app_runs_on_it",
}


@pytest.mark.parametrize("fault", FAULTY, ids=lambda fault: fault.__name__.strip("_"))
def test_p50a_a_faulty_store_is_caught(fault: Callable[[Path], Any], tmp_path: Path) -> None:
    with pytest.raises(AssertionError):
        RULES[FAULTY[fault]](lambda: fault(tmp_path / "ledger"), tmp_path)


def test_p50a_every_rule_has_a_fault_that_breaks_it() -> None:
    assert set(FAULTY.values()) == set(RULES)
