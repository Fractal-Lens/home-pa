"""Read-only local calendar lookup and date-math tools (stdlib calendar + datetime).

Strictly read-only utilities: month layouts, day-of-week lookups, day counts
between dates, and date offsets. No scheduling, events, alarms, or reminders.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, timezone as dt_timezone
from typing import Any

from skein.clocks import parse_timezone
from skein.tools.registry import ToolSpec


def _today(
    now_fn: Callable[[], datetime] | None = None,
    local_timezone: str | None = None,
) -> date:
    if local_timezone and local_timezone.strip():
        tz_obj = parse_timezone(local_timezone)
        now_raw = now_fn() if now_fn is not None else datetime.now(dt_timezone.utc)
        now_utc = (
            now_raw.astimezone(dt_timezone.utc)
            if now_raw.tzinfo is not None
            else now_raw.replace(tzinfo=dt_timezone.utc)
        )
        return now_utc.astimezone(tz_obj).date()
    if now_fn is not None:
        return now_fn().date()
    return datetime.now().astimezone().date()


def _parse_date(
    date_str: str,
    now_fn: Callable[[], datetime] | None = None,
    local_timezone: str | None = None,
) -> date | None:
    cleaned = date_str.strip().lower()
    if cleaned == "today":
        return _today(now_fn, local_timezone)
    if cleaned == "tomorrow":
        return _today(now_fn, local_timezone) + timedelta(days=1)
    if cleaned == "yesterday":
        return _today(now_fn, local_timezone) - timedelta(days=1)
    try:
        return date.fromisoformat(date_str.strip())
    except ValueError:
        return None


def _format_human_date(d: date) -> str:
    return d.strftime("%A, %B %d, %Y").replace(" 0", " ")


def get_month_calendar(year: int, month: int) -> dict[str, Any]:
    """Return a read-only Sunday-first month layout and basic month metadata."""
    try:
        yr = int(year)
        mo = int(month)
    except (TypeError, ValueError):
        return {"error": "'year' and 'month' must be integers."}

    if not (1 <= yr <= 9999):
        return {"error": f"Year {yr} is out of valid range (1-9999)."}
    if not (1 <= mo <= 12):
        return {"error": f"Month {mo} must be between 1 and 12."}

    first_weekday_idx, days_in_month = calendar.monthrange(yr, mo)
    cal_text = calendar.TextCalendar(firstweekday=calendar.SUNDAY).formatmonth(yr, mo).rstrip()
    return {
        "year": yr,
        "month": mo,
        "month_name": calendar.month_name[mo],
        "days_in_month": days_in_month,
        "first_weekday": calendar.day_name[first_weekday_idx],
        "is_leap_year": calendar.isleap(yr),
        "calendar_text": cal_text,
    }


def date_info(
    date_str: str,
    *,
    now_fn: Callable[[], datetime] | None = None,
    default_timezone: str | None = None,
    local_timezone: str | None = None,
) -> dict[str, Any]:
    """Return day-of-week, week number, and metadata for an ISO date or 'today'."""
    effective_tz = default_timezone if default_timezone is not None else local_timezone
    parsed = _parse_date(date_str, now_fn, effective_tz)
    if parsed is None:
        return {"error": f"Invalid date '{date_str}'. Expected 'YYYY-MM-DD' or 'today'."}

    _, days_in_month = calendar.monthrange(parsed.year, parsed.month)
    weekday_name = calendar.day_name[parsed.weekday()]
    iso_year, iso_week, _ = parsed.isocalendar()
    return {
        "date": parsed.isoformat(),
        "formatted": _format_human_date(parsed),
        "weekday": weekday_name,
        "is_weekend": parsed.weekday() >= 5,
        "day_of_year": parsed.timetuple().tm_yday,
        "iso_week": iso_week,
        "iso_year": iso_year,
        "days_in_month": days_in_month,
        "is_leap_year": calendar.isleap(parsed.year),
    }


def days_between(
    start_date: str,
    end_date: str,
    *,
    now_fn: Callable[[], datetime] | None = None,
    default_timezone: str | None = None,
    local_timezone: str | None = None,
) -> dict[str, Any]:
    """Count exact days and weeks between two dates ('YYYY-MM-DD' or 'today')."""
    effective_tz = default_timezone if default_timezone is not None else local_timezone
    d1 = _parse_date(start_date, now_fn, effective_tz)
    d2 = _parse_date(end_date, now_fn, effective_tz)
    if d1 is None:
        return {"error": f"Invalid start_date '{start_date}'. Expected 'YYYY-MM-DD' or 'today'."}
    if d2 is None:
        return {"error": f"Invalid end_date '{end_date}'. Expected 'YYYY-MM-DD' or 'today'."}

    delta = (d2 - d1).days
    abs_days = abs(delta)
    weeks, rem_days = divmod(abs_days, 7)
    direction = "same_day" if delta == 0 else ("future" if delta > 0 else "past")
    return {
        "start_date": d1.isoformat(),
        "start_weekday": calendar.day_name[d1.weekday()],
        "end_date": d2.isoformat(),
        "end_weekday": calendar.day_name[d2.weekday()],
        "days": delta,
        "abs_days": abs_days,
        "weeks": weeks,
        "remaining_days": rem_days,
        "direction": direction,
    }


def offset_date(
    date_str: str,
    days: int,
    *,
    now_fn: Callable[[], datetime] | None = None,
    default_timezone: str | None = None,
    local_timezone: str | None = None,
) -> dict[str, Any]:
    """Find the exact date and weekday N days forward (positive) or backward (negative)."""
    effective_tz = default_timezone if default_timezone is not None else local_timezone
    base = _parse_date(date_str, now_fn, effective_tz)
    if base is None:
        return {"error": f"Invalid date '{date_str}'. Expected 'YYYY-MM-DD' or 'today'."}
    try:
        offset = int(days)
    except (TypeError, ValueError):
        return {"error": "'days' must be an integer."}

    try:
        target = base + timedelta(days=offset)
    except OverflowError:
        return {"error": f"Date offset {offset} days is out of range."}

    return {
        "base_date": base.isoformat(),
        "offset_days": offset,
        "result_date": target.isoformat(),
        "formatted": _format_human_date(target),
        "weekday": calendar.day_name[target.weekday()],
        "is_weekend": target.weekday() >= 5,
    }


def make_calendar_tools(
    *,
    now_fn: Callable[[], datetime] | None = None,
    default_timezone: str | None = None,
    local_timezone: str | None = None,
) -> tuple[ToolSpec, ToolSpec, ToolSpec, ToolSpec]:
    """Build read-only calendar lookup and date-math ToolSpecs."""
    effective_tz = default_timezone if default_timezone is not None else local_timezone

    month_spec = ToolSpec(
        name="get_month_calendar",
        description="Look up a read-only calendar layout and metadata for any year and month.",
        parameters={
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Four-digit year, e.g. 2026."},
                "month": {"type": "integer", "description": "Month number from 1 (January) to 12 (December)."},
            },
            "required": ["year", "month"],
            "additionalProperties": False,
        },
        handler=lambda args: get_month_calendar(args.get("year", 0), args.get("month", 0)),
    )

    info_spec = ToolSpec(
        name="date_info",
        description="Check the day of the week, week number, and details for any YYYY-MM-DD date or 'today'.",
        parameters={
            "type": "object",
            "properties": {
                "date_str": {
                    "type": "string",
                    "description": "Date in 'YYYY-MM-DD' format, or 'today', 'tomorrow', 'yesterday'.",
                }
            },
            "required": ["date_str"],
            "additionalProperties": False,
        },
        handler=lambda args: date_info(
            str(args.get("date_str", "")),
            now_fn=now_fn,
            default_timezone=effective_tz,
        ),
    )

    between_spec = ToolSpec(
        name="days_between",
        description="Count the exact number of days and weeks between two dates.",
        parameters={
            "type": "object",
            "properties": {
                "start_date": {
                    "type": "string",
                    "description": "Start date in 'YYYY-MM-DD' format or 'today'.",
                },
                "end_date": {
                    "type": "string",
                    "description": "End date in 'YYYY-MM-DD' format or 'today'.",
                },
            },
            "required": ["start_date", "end_date"],
            "additionalProperties": False,
        },
        handler=lambda args: days_between(
            str(args.get("start_date", "")),
            str(args.get("end_date", "")),
            now_fn=now_fn,
            default_timezone=effective_tz,
        ),
    )

    offset_spec = ToolSpec(
        name="offset_date",
        description="Find the exact date and day of the week N days ahead (or behind) a starting date.",
        parameters={
            "type": "object",
            "properties": {
                "date_str": {
                    "type": "string",
                    "description": "Starting date in 'YYYY-MM-DD' format or 'today'.",
                },
                "days": {
                    "type": "integer",
                    "description": "Number of days to add (positive) or subtract (negative); e.g. 14 for two weeks ahead.",
                },
            },
            "required": ["date_str", "days"],
            "additionalProperties": False,
        },
        handler=lambda args: offset_date(
            str(args.get("date_str", "")),
            args.get("days", 0),
            now_fn=now_fn,
            default_timezone=effective_tz,
        ),
    )

    return month_spec, info_spec, between_spec, offset_spec
