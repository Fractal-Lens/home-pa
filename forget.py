"""CLI for finding and removing conversation text from Skein's content-addressed raw_pile.

Usage:
    python forget.py --db pa_chat.sqlite3 --session sess_local_pa_default --find "coffee"
    python forget.py --db pa_chat.sqlite3 --session sess_local_pa_default --turn 3
    python forget.py --db pa_chat.sqlite3 --session sess_local_pa_default --turn 3 --yes

Note: Identical text is stored once in raw_pile (content-addressed by SHA-256
fingerprint). Removing a turn appends a raw_removed tombstone for its entries;
the shared raw_pile row is only deleted once every copy referencing it has been
removed.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from skein.errors import SkeinIntegrityError
from skein.ledger import LedgerEntry, SQLiteLedger, verify_chain
from skein.raw_pile import (
    REMOVED_TEXT,
    canonical_raw_json,
    collect_raw_refs,
    dead_refs_from_entries,
    extract_raw_ref,
    hydrate_entries,
    is_ref_removed,
    remove_raw,
)
from skein.tools.notes import note_key, normalize_note_text, replay_notes_entries

DEFAULT_DB = REPO_ROOT / "pa_chat.sqlite3"
DEFAULT_SESSION = "sess_local_pa_default"
DEFAULT_REASON = "user requested removal"


@dataclass(frozen=True)
class _TurnRecord:
    turn: int
    commit_stored: LedgerEntry
    commit_hydrated: LedgerEntry
    tool_calls: tuple[tuple[LedgerEntry, LedgerEntry], ...]


@dataclass(frozen=True)
class _TargetItem:
    entry_seq: int
    label: str
    fingerprint: str | None
    preview: str
    present_in_raw: bool
    inline_legacy: bool


def _preview(text: str, max_len: int = 80) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3] + "..."


def _group_turns(
    stored: Sequence[LedgerEntry],
    hydrated: Sequence[LedgerEntry],
) -> list[_TurnRecord]:
    turns: list[_TurnRecord] = []
    pending_tools: list[tuple[LedgerEntry, LedgerEntry]] = []
    turn_num = 0
    for s_entry, h_entry in zip(stored, hydrated):
        if s_entry.event_type == "tool_call":
            pending_tools.append((s_entry, h_entry))
        elif s_entry.event_type == "turn_committed":
            turn_num += 1
            turns.append(
                _TurnRecord(
                    turn=turn_num,
                    commit_stored=s_entry,
                    commit_hydrated=h_entry,
                    tool_calls=tuple(pending_tools),
                )
            )
            pending_tools.clear()
    return turns


def _turn_search_blobs(turn: _TurnRecord) -> list[str]:
    blobs: list[str] = [
        str(turn.commit_hydrated.payload.get("player_input", "")),
        str(turn.commit_hydrated.payload.get("emission", "")),
    ]
    for _, tc_hydrated in turn.tool_calls:
        blobs.append(str(tc_hydrated.payload.get("name", "")))
        for field_name in ("inputs", "result"):
            val = tc_hydrated.payload.get(field_name)
            if isinstance(val, str):
                blobs.append(val)
            elif val is not None:
                blobs.append(canonical_raw_json(val))
    return blobs


def _find_matching_turns(turns: Sequence[_TurnRecord], query: str) -> list[_TurnRecord]:
    needle = query.casefold()
    matches: list[_TurnRecord] = []
    for turn in turns:
        if any(needle in blob.casefold() for blob in _turn_search_blobs(turn)):
            matches.append(turn)
    return matches


def _live_turn_text_blobs(turn: _TurnRecord) -> list[str]:
    blobs: list[str] = []
    for key in ("player_input", "emission"):
        val = str(turn.commit_hydrated.payload.get(key, ""))
        if val and val != REMOVED_TEXT:
            blobs.append(val)
    for _, tc_hydrated in turn.tool_calls:
        for field_name in ("inputs", "result"):
            val = tc_hydrated.payload.get(field_name)
            if isinstance(val, str):
                if val and val != REMOVED_TEXT:
                    blobs.append(val)
            elif val is not None:
                blobs.append(canonical_raw_json(val))
    return blobs


def _find_resurrected_notes(
    turns: Sequence[_TurnRecord],
    hydrated: Sequence[LedgerEntry],
    target_turn: _TurnRecord,
) -> list[tuple[str, str, list[int]]]:
    """Return `(list_name, item, saved_in_turns)` for items forgetting `target_turn` would revive."""
    target_tool_seqs = {tc_s.seq for tc_s, _ in target_turn.tool_calls}
    if not target_tool_seqs:
        return []

    notes_now = replay_notes_entries(hydrated)
    notes_without = replay_notes_entries(
        [entry for entry in hydrated if entry.seq not in target_tool_seqs]
    )
    now_pairs = {
        (note_key(list_name), note_key(item))
        for list_name, items in notes_now.items()
        for item in items
    }

    resurrected: list[tuple[str, str, list[int]]] = []
    for list_name, items in notes_without.items():
        lk = note_key(list_name)
        for item in items:
            ik = note_key(item)
            if (lk, ik) in now_pairs:
                continue
            saved_turns: list[int] = []
            for turn in turns:
                if turn.turn == target_turn.turn:
                    continue
                for _, tc_h in turn.tool_calls:
                    if str(tc_h.payload.get("name", "")) != "save_note":
                        continue
                    inputs = tc_h.payload.get("inputs")
                    result = tc_h.payload.get("result")
                    if (
                        not isinstance(inputs, Mapping)
                        or not isinstance(result, Mapping)
                        or result.get("error")
                    ):
                        continue
                    s_list = normalize_note_text(
                        str(result.get("list_name") or inputs.get("list_name", ""))
                    )
                    s_item = normalize_note_text(
                        str(result.get("item") or inputs.get("item", ""))
                    )
                    if note_key(s_list) == lk and note_key(s_item) == ik:
                        if turn.turn not in saved_turns:
                            saved_turns.append(turn.turn)
            resurrected.append((list_name, item, saved_turns))
    return resurrected


def _format_blocked_line(
    turn_num: int,
    list_name: str,
    item_name: str,
    saved_turns: Sequence[int],
) -> str:
    if not saved_turns:
        return (
            f'[blocked] Forgetting turn {turn_num} would bring back "{item_name}" '
            f"on {list_name}, which came from an import, not from a turn. "
            "This turn can't be forgotten without bringing it back."
        )
    m_label = ", ".join(str(m) for m in saved_turns)
    return (
        f'[blocked] Forgetting turn {turn_num} alone would bring back "{item_name}" '
        f"on {list_name} (saved in turn {m_label}). "
        f"Forget turn {m_label} first, then turn {turn_num}."
    )


def _find_other_mention_turns(
    turns: Sequence[_TurnRecord],
    target_turn: _TurnRecord,
) -> list[tuple[str, list[int]]]:
    """For each note item touched by `target_turn`, list other turns whose live text mentions it."""
    touched_items: list[str] = []
    seen_keys: set[str] = set()
    for _, tc_h in target_turn.tool_calls:
        tool_name = str(tc_h.payload.get("name", ""))
        if tool_name not in ("save_note", "remove_note"):
            continue
        inputs = tc_h.payload.get("inputs")
        result = tc_h.payload.get("result")
        if not isinstance(inputs, Mapping) or not isinstance(result, Mapping) or result.get("error"):
            continue
        item_text = normalize_note_text(str(result.get("item") or inputs.get("item", "")))
        ik = note_key(item_text)
        if ik and ik not in seen_keys:
            seen_keys.add(ik)
            touched_items.append(item_text)

    mentions: list[tuple[str, list[int]]] = []
    for item_text in touched_items:
        needle = item_text.casefold()
        other_turns = [
            turn.turn
            for turn in turns
            if turn.turn != target_turn.turn
            and any(needle in blob.casefold() for blob in _live_turn_text_blobs(turn))
        ]
        if other_turns:
            mentions.append((item_text, other_turns))
    return mentions


def _collect_turn_targets(
    turn: _TurnRecord,
    raw_map: Mapping[str, str],
    dead_targeted: set[tuple[int, str]],
    max_session_tomb_seq: Mapping[str, int],
) -> list[_TargetItem]:
    targets: list[_TargetItem] = []

    def _add(entry_seq: int, label: str, stored_val: object, hydrated_val: object) -> None:
        fp = extract_raw_ref(stored_val)
        if fp is None:
            text = hydrated_val if isinstance(hydrated_val, str) else canonical_raw_json(hydrated_val)
            targets.append(
                _TargetItem(
                    entry_seq=entry_seq,
                    label=label,
                    fingerprint=None,
                    preview=_preview(text),
                    present_in_raw=False,
                    inline_legacy=True,
                )
            )
            return
        already_dead = is_ref_removed(entry_seq, fp, dead_targeted, max_session_tomb_seq)
        present = (not already_dead) and (fp in raw_map)
        preview = _preview(raw_map[fp]) if present else "[already removed]"
        targets.append(
            _TargetItem(
                entry_seq=entry_seq,
                label=label,
                fingerprint=fp,
                preview=preview,
                present_in_raw=present,
                inline_legacy=False,
            )
        )

    _add(
        turn.commit_stored.seq,
        f"turn {turn.turn} input",
        turn.commit_stored.payload.get("player_input"),
        turn.commit_hydrated.payload.get("player_input", ""),
    )
    _add(
        turn.commit_stored.seq,
        f"turn {turn.turn} reply",
        turn.commit_stored.payload.get("emission"),
        turn.commit_hydrated.payload.get("emission", ""),
    )
    for idx, (tc_stored, tc_hydrated) in enumerate(turn.tool_calls, start=1):
        tool_name = str(tc_stored.payload.get("name", "tool"))
        _add(
            tc_stored.seq,
            f"turn {turn.turn} tool[{idx}] {tool_name} inputs",
            tc_stored.payload.get("inputs"),
            tc_hydrated.payload.get("inputs", ""),
        )
        _add(
            tc_stored.seq,
            f"turn {turn.turn} tool[{idx}] {tool_name} result",
            tc_stored.payload.get("result"),
            tc_hydrated.payload.get("result", ""),
        )

    return targets


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Search or remove conversation text from Skein's content-addressed raw_pile "
            "without breaking the append-only ledger hash chain."
        ),
        epilog=(
            "Note: Identical text is stored once in raw_pile (content-addressed by SHA-256); "
            "the shared row is only deleted once every copy referencing it has been removed."
        ),
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"Path to SQLite ledger file (default: {DEFAULT_DB.name})",
    )
    parser.add_argument(
        "--session",
        default=DEFAULT_SESSION,
        help=f"Ledger session ID (default: {DEFAULT_SESSION})",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--find",
        metavar="TEXT",
        default=None,
        help="List turns matching TEXT (case-insensitive) with their turn numbers.",
    )
    action.add_argument(
        "--turn",
        type=int,
        metavar="N",
        default=None,
        help=(
            "Remove turn N's input, reply, and tool-call texts (dry run unless --yes is given). "
            "Identical text is stored once and is deleted from raw_pile once every copy is removed."
        ),
    )
    parser.add_argument(
        "--reason",
        default=DEFAULT_REASON,
        help=f"Reason recorded in each raw_removed tombstone event (default: {DEFAULT_REASON!r}).",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Apply the removal (without --yes, --turn runs as a dry run).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"Error: database file not found: {args.db}", file=sys.stderr)
        return 1

    ledger = SQLiteLedger(args.db)
    try:
        stored = sorted(ledger.read_all(args.session), key=lambda item: item.seq)
        verify_chain(stored)
        refs = collect_raw_refs(stored)
        raw_map = ledger.read_raw(refs) if refs else {}
        hydrated = hydrate_entries(stored, raw_map)
    except SkeinIntegrityError as exc:
        print(f"[integrity error] {exc}", file=sys.stderr)
        return 1
    finally:
        ledger.close()

    turns = _group_turns(stored, hydrated)

    if args.find is not None:
        matches = _find_matching_turns(turns, args.find)
        if not matches:
            print("No matching turns found.")
            return 0
        for turn in matches:
            user_txt = str(turn.commit_hydrated.payload.get("player_input", ""))
            reply_txt = str(turn.commit_hydrated.payload.get("emission", ""))
            print(f"Turn {turn.turn} ({turn.commit_stored.chronos_ts}):")
            print(f"  user: {_preview(user_txt)}")
            print(f"  assistant: {_preview(reply_txt)}")
            if turn.tool_calls:
                names = ", ".join(str(tc_s.payload.get("name", "tool")) for tc_s, _ in turn.tool_calls)
                print(f"  tools: {names}")
        return 0

    turn_num = int(args.turn)
    if turn_num < 1 or turn_num > len(turns):
        print(
            f"Error: turn {turn_num} not found (session {args.session!r} has {len(turns)} turn(s)).",
            file=sys.stderr,
        )
        return 1

    target_turn = turns[turn_num - 1]
    dead_targeted, max_session_tomb_seq = dead_refs_from_entries(stored)
    targets = _collect_turn_targets(target_turn, raw_map, dead_targeted, max_session_tomb_seq)

    dedup_removable: list[tuple[int, str, list[str], str]] = []
    by_key: dict[tuple[int, str], tuple[list[str], str]] = {}
    for item in targets:
        if item.fingerprint is not None and item.present_in_raw:
            key = (item.entry_seq, item.fingerprint)
            if key in by_key:
                by_key[key][0].append(item.label)
            else:
                labels = [item.label]
                by_key[key] = (labels, item.preview)
                dedup_removable.append((item.entry_seq, item.fingerprint, labels, item.preview))

    blocked = _find_resurrected_notes(turns, hydrated, target_turn)

    if not args.yes:
        print(f"Dry run for turn {turn_num} (no changes made; pass --yes to remove):")
        print(
            "Note: Identical text is stored once in raw_pile; the shared row is only deleted "
            "once every copy referencing it has been removed."
        )
        for item in targets:
            if item.inline_legacy:
                print(f"  [inline legacy - not in raw_pile] {item.label}: {item.preview}")
            elif not item.present_in_raw:
                print(f"  [already removed] {item.label} ({item.fingerprint})")
            else:
                print(f"  [would remove] {item.label} ({item.fingerprint}): {item.preview}")
        for list_name, item_name, saved_turns in blocked:
            print(_format_blocked_line(turn_num, list_name, item_name, saved_turns))
        for _, other_turns in _find_other_mention_turns(turns, target_turn):
            t_list = ", ".join(str(t) for t in other_turns)
            print(
                f"Also mentioned in turn(s) {t_list}: "
                "forget those too if you want this text gone."
            )
        return 0

    if blocked:
        for list_name, item_name, saved_turns in blocked:
            print(_format_blocked_line(turn_num, list_name, item_name, saved_turns))
        return 2

    if not dedup_removable:
        print(f"Nothing to remove for turn {turn_num} (already removed or stored inline).")
        return 0

    for entry_seq, fp, labels, preview in dedup_removable:
        tombstone = remove_raw(
            args.db,
            args.session,
            fp,
            args.reason,
            entry_seq=entry_seq,
        )
        print(f"Removed {', '.join(labels)} ({fp}, tombstone seq={tombstone.seq}): {preview}")
    print(f"Removed {len(dedup_removable)} raw item(s) for turn {turn_num}.")

    cleanup_ledger = SQLiteLedger(args.db)
    try:
        cleaned = cleanup_ledger.checkpoint_truncate()
    finally:
        cleanup_ledger.close()
    if cleaned:
        print("Disk cleanup: done.")
    else:
        print(
            "Disk cleanup: deferred (another connection is busy); "
            "the text clears at the next checkpoint."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
