"""Chronos & Morpheus clocks for Skein 2.1.

Implements Skein 2.1 Step 3 (two clocks; bands outside current time never load):
- Chronos: hard UTC timestamps supplied by the harness on ledger entries.
- Morpheus: authored time bands resolved deterministically against Chronos.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
import re
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from skein.errors import SkeinInputError

_OFFSET_RE = re.compile(r"^([+-])(\d{2}):(\d{2})$")
_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")


class ClockError(SkeinInputError):
    """Raised on invalid clock, offset, or Morpheus timetable definitions."""


@dataclass(frozen=True)
class TimeBand:
    """One authored Morpheus time band."""

    band_id: str
    start_str: str
    end_str: str
    start_minutes: int
    end_minutes: int
    element: ET.Element


def parse_utc_offset(offset_str: str) -> timezone:
    """Parse a deterministic '+HH:MM' or '-HH:MM' offset into a stdlib timezone."""
    match = _OFFSET_RE.match(offset_str.strip())
    if not match:
        raise ClockError(f"invalid UTC offset {offset_str!r}; expected +HH:MM or -HH:MM")
    sign_str, hh_str, mm_str = match.groups()
    hours, minutes = int(hh_str), int(mm_str)
    if hours > 23 or minutes > 59:
        raise ClockError(f"UTC offset out of range: {offset_str!r}")
    delta = timedelta(hours=hours, minutes=minutes)
    if sign_str == "-":
        delta = -delta
    return timezone(delta)


def parse_hhmm_minutes(hhmm: str) -> int:
    """Parse 'HH:MM' (00:00 through 24:00) into minutes since midnight."""
    match = _HHMM_RE.match(hhmm.strip())
    if not match:
        raise ClockError(f"invalid HH:MM time {hhmm!r}")
    hours, minutes = int(match.group(1)), int(match.group(2))
    if hours == 24 and minutes == 0:
        return 1440
    if hours > 23 or minutes > 59:
        raise ClockError(f"HH:MM out of range: {hhmm!r}")
    return hours * 60 + minutes


def parse_timezone(tz_str: str) -> tzinfo:
    """Parse an IANA timezone name (via zoneinfo) or legacy '+HH:MM'/'-HH:MM' offset."""
    cleaned = tz_str.strip()
    if not cleaned:
        raise ClockError("timezone must be a non-empty IANA name or UTC offset")
    if _OFFSET_RE.match(cleaned):
        return parse_utc_offset(cleaned)
    try:
        return ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ClockError(
            f"invalid timezone {tz_str!r}; expected an IANA timezone like 'America/Los_Angeles' or +HH:MM/-HH:MM"
        ) from exc


def validate_band_coverage(bands: Sequence[TimeBand]) -> None:
    """Verify Morpheus bands cover all 24 hours (00:00-24:00) with no gaps and no overlaps."""
    if not bands:
        raise ClockError("timetable has no bands")

    owners: list[list[str]] = [[] for _ in range(1440)]
    for band in bands:
        start, end = band.start_minutes, band.end_minutes
        if start < end:
            ranges = [(start, end)]
        elif start > end:
            ranges = [(start, 1440), (0, end)]
        else:
            ranges = [(0, 1440)]
        for lo, hi in ranges:
            for minute in range(lo, hi):
                owners[minute].append(band.band_id)

    for minute, ids in enumerate(owners):
        if len(ids) > 1:
            hh, mm = divmod(minute, 60)
            raise ClockError(
                f"timetable bands overlap at {hh:02d}:{mm:02d} ({', '.join(ids)}); "
                "bands must cover all 24 hours with no overlaps"
            )

    gap_start: int | None = None
    for minute, ids in enumerate(owners):
        if not ids:
            gap_start = minute
            break
    if gap_start is not None:
        gap_end = gap_start
        while gap_end < 1440 and not owners[gap_end]:
            gap_end += 1
        sh, sm = divmod(gap_start, 60)
        eh, em = divmod(gap_end, 60)
        raise ClockError(
            f"timetable bands have a gap from {sh:02d}:{sm:02d} to {eh:02d}:{em:02d}; "
            "bands must cover all 24 hours with no gaps"
        )


def resolve_band(
    bands: Sequence[TimeBand],
    chronos_utc: datetime,
    local_tz: tzinfo,
) -> TimeBand:
    """Resolve the active Morpheus band against Chronos UTC time."""
    if not bands:
        raise ClockError("timetable has no bands")
    if chronos_utc.tzinfo is None:
        raise ClockError("chronos_utc must be timezone-aware")

    local_dt = chronos_utc.astimezone(local_tz)
    minute_of_day = local_dt.hour * 60 + local_dt.minute

    for band in bands:
        start, end = band.start_minutes, band.end_minutes
        if start < end:
            if start <= minute_of_day < end:
                return band
        elif start > end:
            # Overnight wrap-around band (e.g., 17:00 -> 08:00).
            if minute_of_day >= start or minute_of_day < end:
                return band
        else:
            # 24-hour band (start == end).
            return band

    raise ClockError(f"no Morpheus band covers local time {local_dt.strftime('%H:%M')}")
