"""Writes the line under a reply that says what really changed on your lists (P45).

Receipts never come from model prose: every line is built from committed
`tool_call` results in the ledger, plus a single harness-owned heads-up line
when a reply claims a list/note change even though nothing committed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any

from skein.claims import heads_up
from skein.ledger import LedgerEntry
from skein.raw_pile import REMOVED_TEXT
from skein.tools.notes import apply_note_entry

HEADS_UP = (
    "Heads up: your lists didn't change just now. "
    "Ask me again if you want the change made."
)
NOTHING_SAVED = "Your lists didn't change."


def _save_note_receipt(result: dict[str, Any]) -> str | None:
    if result.get("saved") is True:
        return f"Added to {result.get('list_name', '')}: {result.get('item', '')}"
    if result.get("already_exists") is True:
        return f"Already on {result.get('list_name', '')}: {result.get('item', '')}"
    if "error" in result:
        return f"Not added: {result['error']}"
    return None


def _remove_note_receipt(result: dict[str, Any]) -> str | None:
    if result.get("removed") is True:
        return f"Removed from {result.get('list_name', '')}: {result.get('item', '')}"
    if result.get("removed") is False:
        return f"Not on {result.get('list_name', '')}: {result.get('item', '')}"
    if "error" in result:
        return f"Not removed: {result['error']}"
    return None


_RECEIPT_BUILDERS: dict[str, Callable[[dict[str, Any]], str | None]] = {
    "save_note": _save_note_receipt,
    "remove_note": _remove_note_receipt,
}


def turns_with_lists(
    entries: Sequence[LedgerEntry],
) -> Iterator[tuple[list[LedgerEntry], LedgerEntry, dict[str, tuple[str, ...]]]]:
    """Walk replayed ledger entries once and yield each turn with its post-turn lists.

    Yields `(tool_call_entries, turn_committed_entry, lists)` where `lists` maps
    every list name seen so far to a tuple of its items right after that turn
    (emptied lists remain in the mapping with an empty tuple).
    """
    list_display: dict[str, str] = {}
    items_by_list: dict[str, dict[str, str]] = {}
    known_lists: dict[str, str] = {}
    pending_tools: list[LedgerEntry] = []
    for entry in entries:
        etype = entry.event_type
        if etype == "tool_call":
            pending_tools.append(entry)
            apply_note_entry(list_display, items_by_list, entry)
            for lk, disp in list_display.items():
                known_lists.setdefault(lk, disp)
        elif etype == "notes_import":
            apply_note_entry(list_display, items_by_list, entry)
            for lk, disp in list_display.items():
                known_lists.setdefault(lk, disp)
        elif etype == "turn_committed":
            snapshot = {
                list_display.get(lk, known_lists[lk]): (
                    tuple(items_by_list[lk].values()) if lk in items_by_list else ()
                )
                for lk in sorted(known_lists)
            }
            yield pending_tools, entry, snapshot
            pending_tools = []


def group_turns(
    entries: Sequence[LedgerEntry],
) -> list[tuple[list[LedgerEntry], LedgerEntry]]:
    """Group replayed ledger entries into `(tool_call_entries, turn_committed_entry)` pairs.

    Walks entries in order: `tool_call` entries accumulate until the next
    `turn_committed` entry closes the group; all other event types are ignored.
    """
    return [
        (tc_entries, turn_entry)
        for tc_entries, turn_entry, _ in turns_with_lists(entries)
    ]


def turn_receipts(
    tool_call_entries: Sequence[LedgerEntry],
    turn_committed_entry: LedgerEntry,
    lists: Mapping[str, Iterable[str]] | None = None,
) -> tuple[str, ...]:
    """Build immutable harness receipt lines for one committed turn."""
    payload = turn_committed_entry.payload
    emission = str(payload.get("emission", ""))
    player_input = str(payload.get("player_input", ""))
    if emission == REMOVED_TEXT or player_input == REMOVED_TEXT:
        return ()

    lines: list[str] = []
    committed_write = False
    read_back = False
    for tc in tool_call_entries:
        tc_payload = tc.payload
        name = str(tc_payload.get("name", ""))
        if name == "get_notes":
            read_back = True
        builder = _RECEIPT_BUILDERS.get(name)
        if builder is None:
            continue
        result = tc_payload.get("result")
        if not isinstance(result, dict):
            continue
        if result.get("saved") is True or result.get("removed") is True:
            committed_write = True
        line = builder(result)
        if line:
            lines.append(line)

    if not committed_write and heads_up(
        player_input,
        emission,
        lists if lists is not None else {},
        read_back=read_back,
        explained=bool(lines),
    ):
        lines.append(HEADS_UP)

    return tuple(lines)
