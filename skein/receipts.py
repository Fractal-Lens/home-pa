"""Pure, harness-owned turn receipts derived strictly from replayed ledger entries (Block 17a, P45).

Receipts never come from model prose: every line is built from committed
`tool_call` results in the ledger, plus a single harness-owned heads-up line
when a reply claims a list/note change even though nothing committed.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import re
from typing import Any

from skein.ledger import LedgerEntry
from skein.raw_pile import REMOVED_TEXT

HEADS_UP = (
    "Heads up: nothing was actually saved. "
    "Ask me again if you want the change made."
)
NOTHING_SAVED = "Nothing was saved."

CLAIM_PATTERN = re.compile(
    r"\b(?:added|saved|stored|put|removed|deleted|crossed|noted|jotted)\b"
    r"[^.!?\r\n]{0,60}"
    r"\b(?:to|on|onto|from|off|in|into|under)\b",
    re.IGNORECASE,
)


def _save_note_receipt(result: dict[str, Any]) -> str | None:
    if result.get("saved") is True:
        return f"Saved to {result.get('list_name', '')}: {result.get('item', '')}"
    if result.get("already_exists") is True:
        return f"Already on {result.get('list_name', '')}: {result.get('item', '')}"
    if "error" in result:
        return f"Not saved: {result['error']}"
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


def group_turns(
    entries: Sequence[LedgerEntry],
) -> list[tuple[list[LedgerEntry], LedgerEntry]]:
    """Group replayed ledger entries into `(tool_call_entries, turn_committed_entry)` pairs.

    Walks entries in order: `tool_call` entries accumulate until the next
    `turn_committed` entry closes the group; all other event types are ignored.
    """
    groups: list[tuple[list[LedgerEntry], LedgerEntry]] = []
    pending_tools: list[LedgerEntry] = []
    for entry in entries:
        if entry.event_type == "tool_call":
            pending_tools.append(entry)
        elif entry.event_type == "turn_committed":
            groups.append((pending_tools, entry))
            pending_tools = []
    return groups


def turn_receipts(
    tool_call_entries: Sequence[LedgerEntry],
    turn_committed_entry: LedgerEntry,
) -> tuple[str, ...]:
    """Build immutable harness receipt lines for one committed turn."""
    payload = turn_committed_entry.payload
    emission = str(payload.get("emission", ""))
    player_input = str(payload.get("player_input", ""))
    if emission == REMOVED_TEXT or player_input == REMOVED_TEXT:
        return ()

    lines: list[str] = []
    committed_write = False
    for tc in tool_call_entries:
        tc_payload = tc.payload
        name = str(tc_payload.get("name", ""))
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

    if not committed_write and CLAIM_PATTERN.search(emission):
        lines.append(HEADS_UP)

    return tuple(lines)
