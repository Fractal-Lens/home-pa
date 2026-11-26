"""Live local and world time tool using Python's built-in datetime and zoneinfo.

Uses `zoneinfo.ZoneInfo` backed by the required `tzdata` IANA timezone database so
all world zones (including Southern Hemisphere DST and half/quarter-hour offsets)
resolve accurately on Windows, macOS, and Linux, plus fixed UTC offsets like "-05:00".
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone as dt_timezone, tzinfo
import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from skein.tools.registry import ToolSpec

_OFFSET_RE = re.compile(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?$", re.IGNORECASE)


def _resolve_timezone(
    tz_name: str,
    now_utc: datetime,
    *,
    local_timezone: str | None = None,
) -> tuple[tzinfo, str] | None:
    cleaned = tz_name.strip()
    if not cleaned or cleaned.lower() == "local":
        if local_timezone and local_timezone.strip():
            return _resolve_timezone(local_timezone.strip(), now_utc)
        local_dt = now_utc.astimezone()
        tz = local_dt.tzinfo or dt_timezone.utc
        return tz, local_dt.tzname() or "local"

    # 1. Standard IANA timezone database via zoneinfo + required tzdata.
    try:
        zi = ZoneInfo(cleaned)
        return zi, cleaned
    except (ZoneInfoNotFoundError, ValueError):
        pass

    # 2. Fixed UTC offset strings like "+09:00", "-05:00", "UTC-8".
    offset_match = _OFFSET_RE.fullmatch(cleaned)
    if offset_match:
        sign_str, hh_str, mm_str = offset_match.groups()
        hours = int(hh_str)
        minutes = int(mm_str or "0")
        if hours <= 14 and minutes < 60:
            delta = timedelta(hours=hours, minutes=minutes)
            if sign_str == "-":
                delta = -delta
            label = f"UTC{sign_str}{hours:02d}:{minutes:02d}"
            return dt_timezone(delta, name=label), label

    return None


def get_current_time(
    timezone: str = "local",
    *,
    now_fn: Callable[[], datetime] | None = None,
    default_timezone: str | None = None,
    local_timezone: str | None = None,
) -> dict[str, Any]:
    """Return live current time in 12-hour and ISO formats for household local or world timezones."""
    now_raw = now_fn() if now_fn is not None else datetime.now(dt_timezone.utc)
    now_utc = now_raw.astimezone(dt_timezone.utc) if now_raw.tzinfo else now_raw.replace(tzinfo=dt_timezone.utc)
    effective_tz = default_timezone if default_timezone is not None else local_timezone

    resolved = _resolve_timezone(timezone, now_utc, local_timezone=effective_tz)
    if resolved is None:
        return {
            "error": (
                f"Unknown timezone '{timezone}'. Use 'local', an IANA timezone like "
                "'America/New_York' or 'Asia/Tokyo', or a UTC offset like '-05:00'."
            )
        }

    tz_obj, tz_label = resolved
    local_dt = now_utc.astimezone(tz_obj)
    hour_12 = local_dt.hour % 12 or 12
    meridiem = "AM" if local_dt.hour < 12 else "PM"
    time_12h = f"{hour_12}:{local_dt.minute:02d} {meridiem}"
    time_24h = f"{local_dt.hour:02d}:{local_dt.minute:02d}"

    return {
        "timezone": tz_label,
        "timezone_abbr": local_dt.tzname() or tz_label,
        "time_12h": time_12h,
        "time_24h": time_24h,
        "date": local_dt.strftime("%A, %B %d, %Y").replace(" 0", " "),
        "iso_8601": local_dt.isoformat(timespec="seconds"),
    }


def make_time_tool(
    *,
    now_fn: Callable[[], datetime] | None = None,
    default_timezone: str | None = None,
    local_timezone: str | None = None,
) -> ToolSpec:
    """Build the ToolSpec for `get_current_time`."""
    effective_tz = default_timezone if default_timezone is not None else local_timezone

    def _handler(args: Mapping[str, Any]) -> dict[str, Any]:
        tz_arg = args.get("timezone", "local")
        if not isinstance(tz_arg, str) or not tz_arg.strip():
            tz_arg = "local"
        return get_current_time(tz_arg, now_fn=now_fn, default_timezone=effective_tz)

    return ToolSpec(
        name="get_current_time",
        description=(
            "Get the exact current date and time in 12-hour format for the user's local "
            "timezone ('local') or any world IANA timezone (e.g. 'America/New_York', 'Asia/Tokyo')."
        ),
        parameters={
            "type": "object",
            "properties": {
                "timezone": {
                    "type": "string",
                    "description": "IANA timezone name (e.g. 'Asia/Tokyo', 'Europe/London') or 'local' for local time.",
                }
            },
            "required": ["timezone"],
            "additionalProperties": False,
        },
        handler=_handler,
    )
