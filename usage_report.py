"""Shows the tokens used and the estimated cost for each day, from the ledger.

Usage:
    python usage_report.py --db pa_chat.sqlite3 --session sess_local_pa_default
    python usage_report.py --db pa_chat.sqlite3 --session sess_local_pa_default --days 30
    python usage_report.py --db pa_chat.sqlite3 --session sess_local_pa_default --days 0  # all time
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from skein.errors import SkeinIntegrityError
from skein.ledger import SQLiteLedger, verify_chain

DEFAULT_DB = REPO_ROOT / "pa_chat.sqlite3"
DEFAULT_SESSION = "sess_local_pa_default"
DEFAULT_DAYS = 7

# Estimated API prices in USD per 1,000,000 tokens.
# Re-check prices against the current provider pricing page before relying on these estimates.
PRICES_PER_MILLION: dict[str, dict[str, float]] = {
    "gpt-6.1-terra": {
        "input": 1.00,
        "cached": 0.05,
        "cache_write": 1.25,
        "output": 5.00,
    },
    "gpt-6-luna": {
        "input": 0.10,
        "cached": 0.01,
        "cache_write": 0.125,
        "output": 0.50,
    },
}


@dataclass(frozen=True)
class DayUsage:
    """Aggregated token counts and estimated USD cost for one UTC calendar day."""

    day: str
    turns: int
    input_tokens: int
    cached_tokens: int
    cache_write_tokens: int
    uncached_tokens: int
    output_tokens: int
    tool_calls: int
    estimated_cost_usd: float


@dataclass(frozen=True)
class UsageReport:
    """Complete multi-day usage summary for one ledger session."""

    session_id: str
    days_window: int
    days: tuple[DayUsage, ...]
    total_turns: int
    total_input: int
    total_cached: int
    total_cache_write: int
    total_uncached: int
    total_output: int
    total_tool_calls: int
    total_cost_usd: float
    unknown_models: tuple[str, ...] = ()


def _parse_utc_date(chronos_ts: str) -> date:
    cleaned = chronos_ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).date()


def estimate_turn_cost_usd(
    model: str,
    *,
    uncached_tokens: int,
    cached_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
    price_table: Mapping[str, Mapping[str, float]] = PRICES_PER_MILLION,
) -> float | None:
    """Return estimated USD cost for one turn, or None if `model` is not in `price_table`."""
    rates = price_table.get(model)
    if rates is None:
        return None
    return (
        uncached_tokens * rates["input"]
        + cached_tokens * rates["cached"]
        + cache_write_tokens * rates["cache_write"]
        + output_tokens * rates["output"]
    ) / 1_000_000.0


def build_usage_report(
    db_path: Path | str,
    session_id: str,
    *,
    days: int = DEFAULT_DAYS,
    now_utc: datetime | None = None,
    price_table: Mapping[str, Mapping[str, float]] = PRICES_PER_MILLION,
) -> UsageReport:
    """Verify the ledger chain and summarize per-day usage for `session_id`."""
    if days < 0:
        raise ValueError("days must be >= 0 (0 means all time)")

    ref_now = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
    cutoff_date: date | None = (
        ref_now.date() - timedelta(days=days - 1) if days > 0 else None
    )

    ledger = SQLiteLedger(db_path)
    try:
        stored = sorted(ledger.read_all(session_id), key=lambda item: item.seq)
        verify_chain(stored)
    finally:
        ledger.close()

    buckets: dict[str, dict[str, Any]] = {}
    unknown_models: set[str] = set()

    for entry in stored:
        if entry.event_type != "turn_committed":
            continue
        entry_date = _parse_utc_date(entry.chronos_ts)
        if cutoff_date is not None and entry_date < cutoff_date:
            continue

        day_key = entry_date.isoformat()
        bucket = buckets.setdefault(
            day_key,
            {
                "turns": 0,
                "input": 0,
                "cached": 0,
                "cache_write": 0,
                "uncached": 0,
                "output": 0,
                "tool_calls": 0,
                "cost": 0.0,
            },
        )
        bucket["turns"] += 1

        usage = entry.payload.get("usage")
        if not isinstance(usage, Mapping):
            continue

        in_tok = int(usage.get("input_tokens") or 0)
        cached_tok = int(usage.get("cached_tokens") or 0)
        cw_tok = int(usage.get("cache_write_tokens") or 0)
        uncached_tok = max(0, in_tok - cached_tok - cw_tok)
        out_tok = int(usage.get("output_tokens") or 0)
        raw_tc = usage.get("tool_calls", 0)
        tc_count = int(raw_tc) if isinstance(raw_tc, int) else len(raw_tc)
        model = str(usage.get("model", ""))

        bucket["input"] += in_tok
        bucket["cached"] += cached_tok
        bucket["cache_write"] += cw_tok
        bucket["uncached"] += uncached_tok
        bucket["output"] += out_tok
        bucket["tool_calls"] += tc_count

        if model:
            turn_cost = estimate_turn_cost_usd(
                model,
                uncached_tokens=uncached_tok,
                cached_tokens=cached_tok,
                cache_write_tokens=cw_tok,
                output_tokens=out_tok,
                price_table=price_table,
            )
            if turn_cost is None:
                unknown_models.add(model)
            else:
                bucket["cost"] += turn_cost

    day_rows = tuple(
        DayUsage(
            day=day_key,
            turns=b["turns"],
            input_tokens=b["input"],
            cached_tokens=b["cached"],
            cache_write_tokens=b["cache_write"],
            uncached_tokens=b["uncached"],
            output_tokens=b["output"],
            tool_calls=b["tool_calls"],
            estimated_cost_usd=b["cost"],
        )
        for day_key, b in sorted(buckets.items())
    )

    return UsageReport(
        session_id=session_id,
        days_window=days,
        days=day_rows,
        total_turns=sum(d.turns for d in day_rows),
        total_input=sum(d.input_tokens for d in day_rows),
        total_cached=sum(d.cached_tokens for d in day_rows),
        total_cache_write=sum(d.cache_write_tokens for d in day_rows),
        total_uncached=sum(d.uncached_tokens for d in day_rows),
        total_output=sum(d.output_tokens for d in day_rows),
        total_tool_calls=sum(d.tool_calls for d in day_rows),
        total_cost_usd=sum(d.estimated_cost_usd for d in day_rows),
        unknown_models=tuple(sorted(unknown_models)),
    )


def format_usage_report(report: UsageReport) -> str:
    """Format a `UsageReport` as a clean, human-readable ASCII table."""
    window_label = f"last {report.days_window} day(s)" if report.days_window > 0 else "all time"
    lines = [
        f"Usage Report — session={report.session_id} ({window_label})",
        "-" * 92,
    ]
    if not report.days:
        lines.append("No committed turns found in this window.")
        return "\n".join(lines)

    header = (
        f"{'Date':<12} {'Turns':>5} {'Input':>10} {'Cached':>10} "
        f"{'CacheWrite':>10} {'Uncached':>10} {'Output':>10} {'Est. Cost':>12}"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for d in report.days:
        lines.append(
            f"{d.day:<12} {d.turns:>5} {d.input_tokens:>10} {d.cached_tokens:>10} "
            f"{d.cache_write_tokens:>10} {d.uncached_tokens:>10} {d.output_tokens:>10} "
            f"${d.estimated_cost_usd:>10.6f}"
        )
    lines.append("-" * len(header))
    lines.append(
        f"{'TOTAL':<12} {report.total_turns:>5} {report.total_input:>10} {report.total_cached:>10} "
        f"{report.total_cache_write:>10} {report.total_uncached:>10} {report.total_output:>10} "
        f"${report.total_cost_usd:>10.6f}"
    )
    if report.unknown_models:
        lines.append(
            f"Note: unpriced model(s) excluded from cost estimate: {', '.join(report.unknown_models)}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Summarize per-day token usage and estimated API cost from Skein's SQLite ledger. "
            "Re-check PRICES_PER_MILLION in usage_report.py against current provider pricing."
        )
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
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"Number of UTC days to include (default: {DEFAULT_DAYS}; 0 = all time)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.days < 0:
        print("Error: --days must be >= 0.", file=sys.stderr)
        return 2
    if not args.db.exists():
        print(f"Error: database file not found: {args.db}", file=sys.stderr)
        return 1

    try:
        report = build_usage_report(args.db, args.session, days=args.days)
    except SkeinIntegrityError as exc:
        print(f"[integrity error] {exc}", file=sys.stderr)
        return 1

    print(format_usage_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
