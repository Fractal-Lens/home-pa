"""Minimal terminal prompt-and-reply runner for the Skein flat PA harness.

Run with:
    py chat.py
    py chat.py --debug   (shows per-turn band, frozen hash, and token/cache stats)

Expects `OPENAI_API_KEY` in a local `.env` file or the environment (and
optionally `OPENAI_MODEL`, defaulting to `gpt-6-luna`, and
`OPENAI_SERVICE_TIER`, defaulting to `default`). Stores stateful
conversation history in a local append-only SQLite ledger (`pa_dev.sqlite3`).
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
import secrets
import sys

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from adapters.env import load_dotenv
from adapters.openai_seat import (
    DEFAULT_MODEL,
    OpenAINarratorSeat,
    check_model_allowed,
    resolve_model_name,
)
from skein import (
    CartridgeValidationError,
    CommandContext,
    SQLiteLedger,
    SkeinEngine,
    SkeinIntegrityError,
    build_default_registry,
    build_default_tool_registry,
    check_tool_lines,
    load_cartridge,
)

DEFAULT_CARTRIDGE = REPO_ROOT / "cartridges" / "pa_v1" / "blueprint.xml"
DEFAULT_DB = REPO_ROOT / "pa_dev.sqlite3"
DEFAULT_ENV = REPO_ROOT / ".env"
DEFAULT_SESSION = "sess_local_pa_default"


def format_receipt_lines(receipts: Sequence[str]) -> str:
    """Format harness receipt lines for terminal display (empty string when none)."""
    return "\n".join(f"  - {line}" for line in receipts)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Skein flat PA terminal chat")
    parser.add_argument(
        "--model",
        default=None,
        help=f"OpenAI model name (overrides OPENAI_MODEL; default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--session",
        default=DEFAULT_SESSION,
        help=f"Opaque ledger session ID (default: {DEFAULT_SESSION})",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Start a brand-new session ID with empty conversation history",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"Path to SQLite ledger file (default: {DEFAULT_DB.name})",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Show per-turn telemetry (turn count, band, frozen hash, token/cache counts)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv(DEFAULT_ENV)
    args = parse_args(argv)
    session_id = f"sess_pa_{secrets.token_hex(16)}" if args.reset else args.session

    cartridge = load_cartridge(DEFAULT_CARTRIDGE)
    tools = build_default_tool_registry(
        db_path=args.db,
        default_timezone=cartridge.timezone_name,
        session_id=session_id,
    )
    try:
        model_name = resolve_model_name(args.model)
        if check_model_allowed(model_name):
            print(f"Model override in use: {model_name} (MODEL_OVERRIDE).")
        check_tool_lines(cartridge, tools.list_tools())
        seat = OpenAINarratorSeat(
            model=args.model,
            allow_untagged_fallback=True,
            tool_registry=tools,
        )
    except (RuntimeError, ValueError, CartridgeValidationError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    ledger = SQLiteLedger(args.db)
    engine = SkeinEngine(cartridge, ledger, narrator_seat=seat, tool_registry=tools)
    commands = build_default_registry()

    try:
        try:
            logged_releases = engine.ensure_startup_releases(session_id)
            _, existing_state = engine.replay_state(session_id)
        except SkeinIntegrityError as exc:
            print(f"[integrity error] {exc}", file=sys.stderr)
            return 1
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        if args.debug:
            for rel in logged_releases:
                print(f"[{rel.event_type} logged: {rel.payload.get('version', '')}]")

        if args.debug:
            print(
                f"Skein PA ready | db={args.db} | model={seat.model} | session={session_id} "
                f"| prior_turns={existing_state.turns}"
            )
        else:
            print(f"PA ready (db: {args.db}). Type /quit to exit.")
        print()

        prev_frozen_fps = (
            tuple(existing_state.last_fingerprints.get(k) for k in ("P0", "P1", "P2", "P3"))
            if existing_state.last_fingerprints
            else None
        )

        while True:
            try:
                raw = input("You> ")
            except (EOFError, KeyboardInterrupt):
                print("\nBye.")
                break

            if raw.strip().lower() in ("/quit", "/exit"):
                print("Bye.")
                break

            try:
                cmd_result = commands.dispatch(
                    raw,
                    CommandContext(engine=engine, session_id=session_id, seat=seat),
                )
                if cmd_result is not None:
                    print(f"\n{cmd_result.output}\n")
                    continue

                outcome = engine.run_turn(session_id, raw)
            except SkeinIntegrityError as exc:
                print(f"\n[integrity error] {exc}\n")
                continue
            if outcome.verdict == "ingress_error":
                print(f"[rejected] {outcome.emission}\n")
                continue

            if outcome.verdict == "model_error":
                print(f"\n[error] {outcome.emission}")
                receipt_block = format_receipt_lines(outcome.receipts)
                if receipt_block:
                    print(receipt_block)
                print()
                continue

            print(f"\nPA> {outcome.emission}")
            receipt_block = format_receipt_lines(outcome.receipts)
            if receipt_block:
                print(receipt_block)
            print()

            if seat.last_error:
                print(f"[api error: {seat.last_error}]\n")

            curr_frozen = outcome.viewport.frozen_fingerprint if outcome.viewport else ""
            curr_frozen_fps = (
                tuple(outcome.viewport.fingerprints.get(k) for k in ("P0", "P1", "P2", "P3"))
                if outcome.viewport is not None
                else None
            )
            stable = (prev_frozen_fps is None) or (curr_frozen_fps == prev_frozen_fps)
            if curr_frozen_fps is not None:
                prev_frozen_fps = curr_frozen_fps

            if args.debug:
                if seat.last_usage is not None:
                    u = seat.last_usage
                    tag_note = "" if u.emission_tagged else " | untagged"
                    print(
                        f"[turn {outcome.state.turns} | band={outcome.state.active_band_id} "
                        f"| frozen={curr_frozen[-12:]} (stable={stable}) "
                        f"| in={u.input_tokens} "
                        f"(cached={u.cached_tokens}, cache_write={u.cache_write_tokens}) "
                        f"out={u.output_tokens}{tag_note}]\n"
                    )
                else:
                    print(f"[turn {outcome.state.turns} | fallback]\n")
    finally:
        ledger.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
