"""Locked tests for skein.clocks — Chronos & Morpheus time-band resolution.

Covers Skein 2.1 Step 3 (two clocks; bands outside current time never load).
"""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from skein.cartridge import load_cartridge
from skein.clocks import ClockError, parse_hhmm_minutes, parse_timezone, parse_utc_offset, resolve_band


CARTRIDGE_PATH = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"


def test_morpheus_resolves_morning_afternoon_and_wraparound_evening_bands() -> None:
    cartridge = load_cartridge(CARTRIDGE_PATH)
    tz = parse_timezone(cartridge.timezone)

    # 2026-11-21 17:30 UTC == 09:30 local (-08:00) -> morning
    morning = resolve_band(
        cartridge.bands,
        datetime(2026, 11, 21, 17, 30, tzinfo=timezone.utc),
        tz,
    )
    assert morning.band_id == "morning"

    # 2026-11-21 22:15 UTC == 14:15 local (-08:00) -> afternoon
    afternoon = resolve_band(
        cartridge.bands,
        datetime(2026, 11, 21, 22, 15, tzinfo=timezone.utc),
        tz,
    )
    assert afternoon.band_id == "afternoon"

    # 2026-11-22 06:45 UTC == 22:45 local (-08:00) -> evening (overnight wrap)
    late_evening = resolve_band(
        cartridge.bands,
        datetime(2026, 11, 22, 6, 45, tzinfo=timezone.utc),
        tz,
    )
    assert late_evening.band_id == "evening"

    # 2026-11-21 14:15 UTC == 06:15 local (-08:00) -> evening (early morning wrap)
    early_morning = resolve_band(
        cartridge.bands,
        datetime(2026, 11, 21, 14, 15, tzinfo=timezone.utc),
        tz,
    )
    assert early_morning.band_id == "evening"


def test_invalid_offsets_and_naive_timestamps_raise_clock_error() -> None:
    with pytest.raises(ClockError):
        parse_utc_offset("UTC-8")
    with pytest.raises(ClockError):
        parse_hhmm_minutes("25:00")

    cartridge = load_cartridge(CARTRIDGE_PATH)
    tz = parse_timezone(cartridge.timezone)
    with pytest.raises(ClockError, match="timezone-aware"):
        resolve_band(cartridge.bands, datetime(2026, 11, 21, 12, 0), tz)
    with pytest.raises(ClockError):
        parse_timezone("Not/A_Real_Zone")


def test_morpheus_dst_resolution_pst_vs_pdt_and_timezone_name() -> None:
    cartridge = load_cartridge(CARTRIDGE_PATH)
    assert cartridge.timezone_name == "America/Los_Angeles"
    tz = parse_timezone(cartridge.timezone_name)

    # PST (November, UTC-8): 15:30 UTC == 07:30 PST (evening); 16:30 UTC == 08:30 PST (morning)
    assert resolve_band(cartridge.bands, datetime(2026, 11, 21, 15, 30, tzinfo=timezone.utc), tz).band_id == "evening"
    assert resolve_band(cartridge.bands, datetime(2026, 11, 21, 16, 30, tzinfo=timezone.utc), tz).band_id == "morning"

    # PDT (July, UTC-7): 15:30 UTC == 08:30 PDT (morning); 19:30 UTC == 12:30 PDT (afternoon);
    # 00:30 UTC next day == 17:30 PDT (evening).
    assert resolve_band(cartridge.bands, datetime(2026, 7, 15, 15, 30, tzinfo=timezone.utc), tz).band_id == "morning"
    assert resolve_band(cartridge.bands, datetime(2026, 7, 15, 19, 30, tzinfo=timezone.utc), tz).band_id == "afternoon"
    assert resolve_band(cartridge.bands, datetime(2026, 7, 16, 0, 30, tzinfo=timezone.utc), tz).band_id == "evening"
