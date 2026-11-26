"""Ledger-backed notes and lists helpers and tool schemas (Promise P6 / P26).

Lists live strictly in the append-only SQLite ledger (`save_note` and
`remove_note` `tool_call` events, plus legacy `notes_import` events) and are
replayed into `SessionState.notes` via `apply_note_entry`. Both in-turn tool
calls (`InMemoryNotesStore`) and ledger replay share one matching rule:
trim, collapse whitespace, then Python `str.casefold()`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from skein.ledger import LedgerEntry
from skein.tools.registry import ToolSpec

_WS_RE = re.compile(r"\s+")
_OUTSIDE_TURN_ERROR = {"error": "Note tools only run inside a turn."}


def normalize_note_text(text: str) -> str:
    """Trim leading/trailing whitespace and collapse internal whitespace runs."""
    return _WS_RE.sub(" ", text.strip())


def note_key(text: str) -> str:
    """Single canonical matching rule: trim, collapse spaces, then Python str.casefold()."""
    return normalize_note_text(text).casefold()


def apply_note_entry(
    list_display: dict[str, str],
    items_by_list: dict[str, dict[str, str]],
    entry: LedgerEntry,
) -> None:
    """Fold one ledger entry (`tool_call` save/remove_note or `notes_import`) into note state."""
    etype = entry.event_type
    payload = entry.payload

    if etype == "notes_import":
        raw_lists = payload.get("lists")
        if not isinstance(raw_lists, Mapping):
            return
        for raw_list_name, raw_items in raw_lists.items():
            if (
                not isinstance(raw_list_name, str)
                or not isinstance(raw_items, Sequence)
                or isinstance(raw_items, (str, bytes))
            ):
                continue
            disp_list = normalize_note_text(raw_list_name)
            lk = note_key(disp_list)
            if not lk:
                continue
            for raw_item in raw_items:
                if not isinstance(raw_item, str):
                    continue
                disp_item = normalize_note_text(raw_item)
                ik = note_key(disp_item)
                if not ik:
                    continue
                list_display.setdefault(lk, disp_list)
                bucket = items_by_list.setdefault(lk, {})
                bucket.setdefault(ik, disp_item)
        return

    if etype != "tool_call":
        return

    tool_name = str(payload.get("name", ""))
    inputs = payload.get("inputs")
    result = payload.get("result")
    if not isinstance(inputs, Mapping) or not isinstance(result, Mapping) or result.get("error"):
        return

    if tool_name == "save_note":
        disp_list = normalize_note_text(str(result.get("list_name") or inputs.get("list_name", "")))
        disp_item = normalize_note_text(str(result.get("item") or inputs.get("item", "")))
        lk = note_key(disp_list)
        ik = note_key(disp_item)
        if lk and ik:
            list_display.setdefault(lk, disp_list)
            bucket = items_by_list.setdefault(lk, {})
            bucket.setdefault(ik, disp_item)
    elif tool_name == "remove_note":
        disp_list = normalize_note_text(str(result.get("list_name") or inputs.get("list_name", "")))
        disp_item = normalize_note_text(str(result.get("item") or inputs.get("item", "")))
        lk = note_key(disp_list)
        ik = note_key(disp_item)
        if lk and ik and lk in items_by_list:
            items_by_list[lk].pop(ik, None)
            if not items_by_list[lk]:
                del items_by_list[lk]
                list_display.pop(lk, None)


def replay_notes_entries(entries: Sequence[LedgerEntry]) -> dict[str, tuple[str, ...]]:
    """Fold an ordered sequence of ledger entries into `{list_name: (item, ...)}`."""
    list_display: dict[str, str] = {}
    items_by_list: dict[str, dict[str, str]] = {}
    for entry in entries:
        apply_note_entry(list_display, items_by_list, entry)
    return {
        list_display[lk]: tuple(items_by_list[lk].values())
        for lk in sorted(items_by_list)
    }


class InMemoryNotesStore:
    """Per-turn in-memory overlay rebuilt from `SessionState.notes`.

    Allows multi-round tool calls inside one turn to observe earlier adds/removes
    immediately; committed turns persist solely through ledger `tool_call` events.
    """

    def __init__(self, initial_notes: Mapping[str, Sequence[str]] | None = None) -> None:
        self._list_display: dict[str, str] = {}
        self._items_by_list: dict[str, dict[str, str]] = {}
        if initial_notes:
            for raw_list, raw_items in initial_notes.items():
                disp_list = normalize_note_text(str(raw_list))
                lk = note_key(disp_list)
                if not lk:
                    continue
                bucket: dict[str, str] = {}
                for raw_item in raw_items:
                    disp_item = normalize_note_text(str(raw_item))
                    ik = note_key(disp_item)
                    if ik:
                        bucket.setdefault(ik, disp_item)
                if bucket:
                    self._list_display[lk] = disp_list
                    self._items_by_list[lk] = bucket

    def save_note(self, list_name: str, item: str) -> dict[str, Any]:
        clean_list = normalize_note_text(list_name)
        clean_item = normalize_note_text(item)
        lk = note_key(clean_list)
        ik = note_key(clean_item)
        if not lk:
            return {"error": "'list_name' must be a non-empty string."}
        if not ik:
            return {"error": "'item' must be a non-empty string."}

        canonical_list = self._list_display.setdefault(lk, clean_list)
        bucket = self._items_by_list.setdefault(lk, {})
        if ik not in bucket:
            bucket[ik] = clean_item
            saved = True
            already_exists = False
        else:
            saved = False
            already_exists = True

        items = list(bucket.values())
        return {
            "saved": saved,
            "already_exists": already_exists,
            "list_name": canonical_list,
            "item": clean_item,
            "items": items,
            "count": len(items),
        }

    def get_notes(self, list_name: str | None = None) -> dict[str, Any]:
        if list_name is not None and normalize_note_text(list_name):
            target = normalize_note_text(list_name)
            lk = note_key(target)
            if lk in self._items_by_list:
                resolved_name = self._list_display[lk]
                items = list(self._items_by_list[lk].values())
            else:
                resolved_name = target
                items = []
            return {
                "list_name": resolved_name,
                "items": items,
                "count": len(items),
            }

        lists = {
            self._list_display[lk]: list(self._items_by_list[lk].values())
            for lk in sorted(self._items_by_list)
        }
        return {
            "lists": lists,
            "list_count": len(lists),
            "total_items": sum(len(v) for v in lists.values()),
        }

    def remove_note(self, list_name: str, item: str) -> dict[str, Any]:
        clean_list = normalize_note_text(list_name)
        clean_item = normalize_note_text(item)
        lk = note_key(clean_list)
        ik = note_key(clean_item)
        if not lk or not ik:
            return {"error": "'list_name' and 'item' must both be non-empty strings."}

        bucket = self._items_by_list.get(lk)
        if bucket is not None and ik in bucket:
            del bucket[ik]
            removed = True
            if not bucket:
                del self._items_by_list[lk]
                self._list_display.pop(lk, None)
        else:
            removed = False

        remaining = list(self._items_by_list[lk].values()) if lk in self._items_by_list else []
        return {
            "removed": removed,
            "list_name": clean_list,
            "item": clean_item,
            "remaining_items": remaining,
            "count": len(remaining),
        }


def make_note_tools() -> tuple[ToolSpec, ToolSpec, ToolSpec]:
    """Build ToolSpecs for `save_note`, `get_notes`, and `remove_note`.

    Inside a `SkeinEngine` turn, `_RecordingToolRegistry` intercepts these tools
    against `InMemoryNotesStore` built from `SessionState.notes`. Outside a turn,
    the fallback handlers return a clean error dict.
    """

    def _outside_turn(_args: Mapping[str, Any]) -> dict[str, Any]:
        return dict(_OUTSIDE_TURN_ERROR)

    save_spec = ToolSpec(
        name="save_note",
        description="Save a note or item to a named local list (e.g. 'groceries', 'notes', 'to-do').",
        parameters={
            "type": "object",
            "properties": {
                "list_name": {
                    "type": "string",
                    "description": "Name of the list or note group (e.g. 'groceries', 'ideas').",
                },
                "item": {
                    "type": "string",
                    "description": "The note text or item to add to the list.",
                },
            },
            "required": ["list_name", "item"],
            "additionalProperties": False,
        },
        handler=_outside_turn,
    )

    get_spec = ToolSpec(
        name="get_notes",
        description="Read items from a specific named list, or view all saved local lists.",
        parameters={
            "type": "object",
            "properties": {
                "list_name": {
                    "type": ["string", "null"],
                    "description": "Name of the list to fetch, or null to return all saved lists.",
                }
            },
            "required": ["list_name"],
            "additionalProperties": False,
        },
        handler=_outside_turn,
    )

    remove_spec = ToolSpec(
        name="remove_note",
        description="Remove an item from a named local list.",
        parameters={
            "type": "object",
            "properties": {
                "list_name": {
                    "type": "string",
                    "description": "Name of the list containing the item.",
                },
                "item": {
                    "type": "string",
                    "description": "The exact item text to remove from the list.",
                },
            },
            "required": ["list_name", "item"],
            "additionalProperties": False,
        },
        handler=_outside_turn,
    )

    return save_spec, get_spec, remove_spec
