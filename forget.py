"""CLI for finding and removing conversation text from Skein's content-addressed raw_pile.

Usage:
    python forget.py --db pa_chat.sqlite3 --session sess_local_pa_default --find "coffee"
    python forget.py --db pa_chat.sqlite3 --session sess_local_pa_default --turn 3
    python forget.py --db pa_chat.sqlite3 --session sess_local_pa_default --turn 3 --yes

Note: Identical text is stored once in raw_pile (content-addressed by SHA-256
fingerprint), so removing a text removes every copy that references it.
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
    canonical_raw_json,
    collect_raw_refs,
    extract_raw_ref,
    hydrate_entries,
    remove_raw,
)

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


def _collect_turn_targets(
    turn: _TurnRecord,
    raw_map: Mapping[str, str],
) -> list[_TargetItem]:
    targets: list[_TargetItem] = []

    def _add(label: str, stored_val: object, hydrated_val: object) -> None:
        fp = extract_raw_ref(stored_val)
        if fp is None:
            text = hydrated_val if isinstance(hydrated_val, str) else canonical_raw_json(hydrated_val)
            targets.append(
                _TargetItem(
                    label=label,
                    fingerprint=None,
                    preview=_preview(text),
                    present_in_raw=False,
                    inline_legacy=True,
                )
            )
            return
        present = fp in raw_map
        preview = _preview(raw_map[fp]) if present else "[already removed]"
        targets.append(
            _TargetItem(
                label=label,
                fingerprint=fp,
                preview=preview,
                present_in_raw=present,
                inline_legacy=False,
            )
        )

    _add(
        f"turn {turn.turn} input",
        turn.commit_stored.payload.get("player_input"),
        turn.commit_hydrated.payload.get("player_input", ""),
    )
    _add(
        f"turn {turn.turn} reply",
        turn.commit_stored.payload.get("emission"),
        turn.commit_hydrated.payload.get("emission", ""),
    )
    for idx, (tc_stored, tc_hydrated) in enumerate(turn.tool_calls, start=1):
        tool_name = str(tc_stored.payload.get("name", "tool"))
        _add(
            f"turn {turn.turn} tool[{idx}] {tool_name} inputs",
            tc_stored.payload.get("inputs"),
            tc_hydrated.payload.get("inputs", ""),
        )
        _add(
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
            "Note: Identical text is stored once in raw_pile (content-addressed by SHA-256), "
            "so removing a text removes every copy that references the same text."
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
            "Identical text is stored once, so removing it removes every copy."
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
    targets = _collect_turn_targets(target_turn, raw_map)

    dedup_removable: list[tuple[str, list[str], str]] = []
    by_fp: dict[str, tuple[list[str], str]] = {}
    for item in targets:
        if item.fingerprint is not None and item.present_in_raw:
            if item.fingerprint in by_fp:
                by_fp[item.fingerprint][0].append(item.label)
            else:
                labels = [item.label]
                by_fp[item.fingerprint] = (labels, item.preview)
                dedup_removable.append((item.fingerprint, labels, item.preview))

    if not args.yes:
        print(f"Dry run for turn {turn_num} (no changes made; pass --yes to remove):")
        print("Note: Identical text is stored once, so removing it removes every copy.")
        for item in targets:
            if item.inline_legacy:
                print(f"  [inline legacy - not in raw_pile] {item.label}: {item.preview}")
            elif not item.present_in_raw:
                print(f"  [already removed] {item.label} ({item.fingerprint})")
            else:
                print(f"  [would remove] {item.label} ({item.fingerprint}): {item.preview}")
        return 0

    if not dedup_removable:
        print(f"Nothing to remove for turn {turn_num} (already removed or stored inline).")
        return 0

    for fp, labels, preview in dedup_removable:
        tombstone = remove_raw(args.db, args.session, fp, args.reason)
        print(f"Removed {', '.join(labels)} ({fp}, tombstone seq={tombstone.seq}): {preview}")
    print(f"Removed {len(dedup_removable)} raw item(s) for turn {turn_num}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
