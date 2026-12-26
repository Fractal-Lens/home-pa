"""The store contract: what any `LedgerStore` must do (Promise P50, ADR-036).

Each rule below is a function that takes `open_store` and `folder`. `open_store()` opens
the same store again, because the web app opens it for every request and `forget.py`
opens it from another program. `folder` is where a store that uses files keeps them.

`LedgerStore` in `skein/ledger.py` lists five methods. The app and `forget.py` call four
more, so a store needs these too:

- `list_sessions()` returns every session ID in the store, once each.
- `remove_raw(session_id, fingerprint, reason="", *, entry_seq=None, chronos_ts=None)`
  adds a `raw_removed` entry, and deletes the text once no turn or tool call, anyone's,
  still uses it. `collect_raw_refs` in `skein/raw_pile.py` finds what a session still uses.
- `checkpoint_truncate()` clears deleted text out of the store's own files. It returns
  True when that's done, and False when something else was using the store.
- `close()` closes it.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any

from skein import SkeinEngine, load_cartridge
from skein.ledger import GENESIS_HASH, compute_entry_hash, default_hash_recipe, verify_chain
from skein.raw_pile import REMOVED_TEXT, fingerprint, make_raw_ref
from skein.tools.registry import ToolRegistry, build_default_tool_registry
from skein.viewport import Viewport

OpenStore = Callable[[], Any]
Rule = Callable[[OpenStore, Path], None]

RULES: dict[str, Rule] = {}

CARTRIDGE = Path(__file__).resolve().parents[2] / "cartridges" / "pa_v1" / "blueprint.xml"
NOON = datetime(2026, 11, 21, 20, 0, tzinfo=timezone.utc)
FIRST, SECOND = "sess_contract_person1", "sess_contract_person2"


def rule(check: Rule) -> Rule:
    """Add a rule to the contract under its own name."""
    RULES[check.__name__] = check
    return check


def _turn_event(said: str, replied: str) -> tuple[tuple[str, dict[str, Any], None], dict[str, str]]:
    """Return a `turn_committed` event that refers to its texts, and the texts themselves."""
    texts = {fingerprint(text): text for text in (said, replied)}
    payload = {
        "player_input": make_raw_ref(fingerprint(said)),
        "emission": make_raw_ref(fingerprint(replied)),
    }
    return ("turn_committed", payload, None), texts


@rule
def entries_form_an_unbroken_chain(open_store: OpenStore, folder: Path) -> None:
    with closing(open_store()) as store:
        assert store.read_all(FIRST) == [], "an unknown session has no entries"
        assert store.head(FIRST) is None, "an unknown session has no head"
        returned = [
            store.append(
                FIRST,
                "scene_change",
                {"band": f"band{number}"},
                chronos_ts=f"2026-11-21T20:00:0{number}Z",
                layer_fingerprints={"P0": f"fp{number}"},
            )
            for number in range(1, 4)
        ]
        stored = store.read_all(FIRST)
        assert returned == stored, "append returns the entry exactly as it was stored"
        assert store.head(FIRST) == stored[-1], "head is the newest entry"

        previous = GENESIS_HASH
        for number, entry in enumerate(stored, start=1):
            assert entry.seq == number, "entries are numbered 1, 2, 3 with no gap"
            assert entry.prev_hash == previous, "each entry names the hash before it"
            assert entry.hash_recipe == default_hash_recipe(), "each entry names its hash recipe"
            assert entry.entry_hash == compute_entry_hash(
                session_id=FIRST,
                seq=number,
                chronos_ts=f"2026-11-21T20:00:0{number}Z",
                event_type="scene_change",
                payload={"band": f"band{number}"},
                prev_hash=previous,
                layer_fingerprints={"P0": f"fp{number}"},
            ), "each hash covers exactly what was given"
            previous = entry.entry_hash
        verify_chain(stored)


@rule
def what_goes_in_comes_back(open_store: OpenStore, folder: Path) -> None:
    payload = {
        "words": "Café, naïve, 日本語, 🥛 and a \"quote\" with a \\ slash",
        "lines": "one\ntwo\r\nthree\ttabbed",
        "numbers": [0, -1, 1.5, 10**15],
        "nothing": None,
        "switches": {"on": True, "off": False},
        "empty": ["", [], {}],
        "z_before_a": {"z": 1, "a": 2},
        "long": "milk " * 20_000,
    }
    with closing(open_store()) as store:
        store.append(FIRST, "note", payload)
        (entry,) = store.read_all(FIRST)
        assert entry.payload == payload, "a payload comes back exactly as it went in"
        assert datetime.fromisoformat(entry.chronos_ts).tzinfo, "an entry gets a time with a zone"
        verify_chain([entry])


@rule
def sessions_never_mix(open_store: OpenStore, folder: Path) -> None:
    with closing(open_store()) as store:
        for number in range(1, 4):
            store.append(FIRST, "note", {"owner": "person1", "number": number})
            store.append(SECOND, "note", {"owner": "person2", "number": number})
        for session, owner in ((FIRST, "person1"), (SECOND, "person2")):
            entries = store.read_all(session)
            assert [entry.payload["number"] for entry in entries] == [1, 2, 3], "each has only their own"
            assert {entry.payload["owner"] for entry in entries} == {owner}, "people never mix"
            assert {entry.session_id for entry in entries} == {session}
            assert store.head(session).payload["owner"] == owner
            verify_chain(entries)
        assert sorted(store.list_sessions()) == [FIRST, SECOND], "each session is listed once"


@rule
def a_batch_is_all_or_nothing(open_store: OpenStore, folder: Path) -> None:
    turn, texts = _turn_event("add milk", "Added milk.")
    with closing(open_store()) as store:
        assert store.append_batch(FIRST, []) == [], "an empty batch adds nothing"
        added = store.append_batch(
            FIRST,
            [("scene_change", {"band": "day"}, None), turn],
            chronos_ts="2026-11-21T20:00:00Z",
            raw_items=texts,
        )
        before = store.read_all(FIRST)
        assert added == before, "a batch returns its entries in order"
        assert {entry.chronos_ts for entry in added} == {"2026-11-21T20:00:00Z"}
        verify_chain(before)

        lost, lost_texts = _turn_event("this must not be kept", "Nor this.")
        broken_batches: tuple[dict[str, Any], ...] = (
            {"events": [lost, ("note", {"not json": object()}, None)], "raw_items": lost_texts},
            {"events": [lost], "raw_items": {**lost_texts, fingerprint("one thing"): "another"}},
        )
        for broken in broken_batches:
            try:
                store.append_batch(FIRST, idempotency_key="broken", **broken)
            except Exception:  # any refusal will do
                pass
            else:
                raise AssertionError("a batch that can't be stored whole must be refused")
            assert store.read_all(FIRST) == before, "a refused batch leaves no entry behind"
            assert store.read_raw(list(lost_texts)) == {}, "a refused batch leaves no text behind"

        retried = store.append_batch(FIRST, [lost], idempotency_key="broken", raw_items=lost_texts)
        assert store.read_all(FIRST) == [*before, *retried], "a refused batch can be sent again"


@rule
def a_resend_is_stored_once(open_store: OpenStore, folder: Path) -> None:
    turn, texts = _turn_event("add milk", "Added milk.")
    batch = [("scene_change", {"band": "day"}, None), turn]
    with closing(open_store()) as store:
        first = store.append_batch(FIRST, batch, idempotency_key="message-1", raw_items=texts)
        once = store.append(FIRST, "note", {"try": 1}, idempotency_key="message-2")
    with closing(open_store()) as store:
        again = store.append_batch(FIRST, batch, idempotency_key="message-1", raw_items=texts)
        assert again[-1] == first[-1], "a resend returns what was stored the first time"
        assert store.append(FIRST, "note", {"try": 2}, idempotency_key="message-2") == once
        assert store.read_all(FIRST) == [*first, once], "a resend adds nothing"

        store.append(SECOND, "note", {"try": 1}, idempotency_key="message-1")
        assert len(store.read_all(SECOND)) == 1, "one person's key never blocks another's"


@rule
def text_is_found_by_its_fingerprint(open_store: OpenStore, folder: Path) -> None:
    texts = {fingerprint(text): text for text in (f"text {number} 🥛" for number in range(1_200))}
    missing = fingerprint("never stored")
    with closing(open_store()) as store:
        assert store.read_raw([]) == {}
        store.append_batch(FIRST, [("note", {}, None)], raw_items=texts)
        store.append_batch(SECOND, [("note", {}, None)], raw_items=texts)
        found = store.read_raw([*texts, missing])
        assert found == texts, "every stored text is found, and a missing one is left out"


@rule
def stored_entries_never_change(open_store: OpenStore, folder: Path) -> None:
    given = {"items": ["milk"]}
    turn, texts = _turn_event("add milk", "Added milk.")
    with closing(open_store()) as store:
        store.append(FIRST, "note", given)
        store.append_batch(FIRST, [turn], raw_items=texts)
        given["items"].append("changed after storing")
        store.read_all(FIRST)[0].payload["items"] = ["changed after reading"]
        store.head(FIRST).payload.clear()
        entries = store.read_all(FIRST)
        assert entries[0].payload == {"items": ["milk"]}, "what's stored can't be changed from outside"
        assert entries[1].payload == turn[1]

        store.remove_raw(FIRST, fingerprint("add milk"), "asked", entry_seq=2)
        assert store.read_all(FIRST)[:2] == entries, "forgetting never rewrites an old entry"


@rule
def forgetting_deletes_the_text(open_store: OpenStore, folder: Path) -> None:
    other_uses = (
        (FIRST, "turn_committed", "player_input"),
        (FIRST, "turn_committed", "emission"),
        (FIRST, "tool_call", "inputs"),
        (FIRST, "tool_call", "result"),
        (SECOND, "turn_committed", "player_input"),
    )
    with closing(open_store()) as store:
        for number, (session, event_type, field) in enumerate(other_uses):
            secret = f"secret {number}, said twice"
            said = fingerprint(secret)
            turn, texts = _turn_event(secret, "Noted.")
            (first,) = store.append_batch(FIRST, [turn], raw_items=texts)
            other = store.append(session, event_type, {field: make_raw_ref(said)})

            mark = store.remove_raw(FIRST, said, "asked", entry_seq=first.seq)
            assert mark == store.head(FIRST), "forgetting adds one entry to that person's record"
            assert mark.event_type == "raw_removed"
            assert mark.payload == {"fingerprint": said, "reason": "asked", "entry_seq": first.seq}
            still_there = store.read_raw([said]) == {said: secret}
            assert still_there, f"a text stays while a {event_type} entry uses it as its {field}"

            store.remove_raw(session, said, "asked", entry_seq=other.seq)
            assert store.read_raw([said]) == {}, "text nothing refers to any more is deleted"
        for session in (FIRST, SECOND):
            verify_chain(store.read_all(session))
        assert store.checkpoint_truncate() is True, "with nothing else open, the clean-up finishes"

    files = [path for path in folder.rglob("*") if path.is_file()]
    left = [path.name for path in files if b"said twice" in path.read_bytes()]
    assert left == [], "forgotten text is gone from the store's own files"


@rule
def everything_survives_a_restart(open_store: OpenStore, folder: Path) -> None:
    turn, texts = _turn_event("add milk", "Added milk.")
    with closing(open_store()) as store:
        store.append_batch(FIRST, [turn], idempotency_key="message-1", raw_items=texts)
        entries = store.read_all(FIRST)
    with closing(open_store()) as store:
        assert store.read_all(FIRST) == entries, "the record is there after a restart"
        assert store.read_raw(list(texts)) == texts, "so are the texts"
        assert store.list_sessions() == [FIRST]
        assert store.append(FIRST, "note", {}).seq == 2, "and the chain goes on from there"


@rule
def open_copies_see_each_others_writes(open_store: OpenStore, folder: Path) -> None:
    with closing(open_store()) as one, closing(open_store()) as other:
        first = one.append(FIRST, "note", {"from": "one"})
        assert other.head(FIRST) == first, "a write shows in every open copy right away"
        second = other.append(FIRST, "note", {"from": "other"})
        assert second.prev_hash == first.entry_hash
        assert one.read_all(FIRST) == [first, second]


@rule
def writes_at_the_same_moment_all_land(open_store: OpenStore, folder: Path) -> None:
    writers, each = 6, 5
    start = threading.Barrier(writers)
    problems: list[BaseException] = []

    def write(writer: int) -> None:
        try:
            with closing(open_store()) as store:
                start.wait(timeout=10)
                for number in range(each):
                    store.append(FIRST, "note", {"writer": writer, "number": number})
                store.append(FIRST, "note", {"resend": True}, idempotency_key="same-message")
        except BaseException as exc:  # reported below, on the main thread
            problems.append(exc)

    with closing(open_store()):  # so the store exists before the race starts
        pass
    threads = [threading.Thread(target=write, args=(writer,)) for writer in range(writers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "a writer got stuck"
    assert problems == [], f"a writer failed: {problems!r}"

    with closing(open_store()) as store:
        entries = store.read_all(FIRST)
    verify_chain(entries)
    notes = [entry.payload for entry in entries if "writer" in entry.payload]
    landed = sorted((note["writer"], note["number"]) for note in notes)
    assert landed == [(w, n) for w in range(writers) for n in range(each)], "no write is lost"
    assert len(entries) == writers * each + 1, "one message sent six times at once is stored once"


class _ScriptedSeat:
    """A model seat that saves one note and answers, or fails when told to."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_error: str | None = None

    def narrate(self, viewport: Viewport) -> str:
        raise AssertionError("the engine has tools, so it calls narrate_with_tools")

    def narrate_with_tools(self, viewport: Viewport, tools: ToolRegistry) -> str:
        self.calls += 1
        self.last_error = None
        tools.execute("save_note", {"list_name": "groceries", "item": "oat milk"})
        if b"fail please" in viewport.moving_half:
            self.last_error = "the model is down"
            return ""
        return "Added oat milk."


@rule
def the_app_runs_on_it(open_store: OpenStore, folder: Path) -> None:
    cartridge = load_cartridge(CARTRIDGE)
    tools = build_default_tool_registry(default_timezone=cartridge.timezone_name)
    seat = _ScriptedSeat()

    with closing(open_store()) as store:
        engine = SkeinEngine(cartridge, store, narrator_seat=seat, tool_registry=tools)
        failed = engine.run_turn(FIRST, "fail please", now_utc=NOON)
        assert failed.verdict == "model_error"
        assert store.read_all(FIRST) == [], "a failed turn leaves nothing in the store"

        turn = engine.run_turn(FIRST, "add oat milk", now_utc=NOON, message_id="message-1")
        assert turn.verdict == "commit"
        assert any("oat milk" in line for line in turn.receipts), "the receipt comes from the store"

    with closing(open_store()) as store:
        engine = SkeinEngine(cartridge, store, narrator_seat=seat, tool_registry=tools)
        calls = seat.calls
        resent = engine.run_turn(FIRST, "add oat milk", now_utc=NOON, message_id="message-1")
        assert (resent.emission, resent.receipts) == (turn.emission, turn.receipts)
        assert seat.calls == calls, "a resent message never calls the model again"
        _, state = engine.replay_state(FIRST)
        assert state.turns == 1
        assert state.notes == {"groceries": ("oat milk",)}, "lists are rebuilt from the store"

        committed = store.head(FIRST)
        said = fingerprint("add oat milk")
        store.remove_raw(FIRST, said, "asked", entry_seq=committed.seq)
        _, state = engine.replay_state(FIRST)
        assert state.recent_history[0].player_input == REMOVED_TEXT
        assert state.recent_history[0].emission == "Added oat milk."
