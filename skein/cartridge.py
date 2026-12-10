"""Cartridge Blueprint loader and structural validator.

Enforces Claim 8 (one harness, many cartridges), Rule 4 (cartridge cannot touch P0),
and Rule 5 (gated content never appears in P1).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

from skein.canon import CanonError, canonicalize, parse, region_hash
from skein.clocks import (
    ClockError,
    TimeBand,
    parse_hhmm_minutes,
    parse_timezone,
    parse_utc_offset,
    validate_band_coverage,
)
from skein.errors import SkeinInputError
from skein.layers import LAYER_P2, LAYER_P3


class CartridgeValidationError(SkeinInputError):
    """Raised at load time when a cartridge blueprint violates Skein rules."""


@dataclass(frozen=True)
class GatedRegion:
    """A cartridge region withheld until its ledger milestone is committed."""

    region_id: str
    layer: str  # "P2" or "P3"
    gate_milestone: str
    element: ET.Element


@dataclass(frozen=True)
class Cartridge:
    """Validated immutable cartridge blueprint for a flat PA or conversational vertical."""

    cartridge_id: str
    version: str
    p1: ET.Element
    gated_regions: tuple[GatedRegion, ...]
    timezone: str
    bands: tuple[TimeBand, ...]
    authored_lines: dict[str, str]
    utc_offset: str = ""
    content_hash: str = ""

    @property
    def timezone_name(self) -> str:
        """Canonical IANA timezone name (or legacy UTC offset) configured on the timetable."""
        return self.timezone


def _require_single(root: ET.Element, tag: str) -> ET.Element:
    matches = root.findall(tag)
    if len(matches) != 1:
        raise CartridgeValidationError(
            f"expected exactly one <{tag}> in cartridge, found {len(matches)}"
        )
    return matches[0]


def load_cartridge(path: Path | str) -> Cartridge:
    """Load and validate a Skein cartridge blueprint XML file."""
    raw_bytes = Path(path).read_bytes()
    try:
        root = parse(raw_bytes)
    except CanonError as exc:
        raise CartridgeValidationError(f"invalid house XML in cartridge: {exc}") from exc

    if root.tag != "cartridge":
        raise CartridgeValidationError(f"root element must be <cartridge>, got <{root.tag}>")

    # Viewport Rule 4: Cartridges are strictly forbidden from defining or overriding <p0>.
    if root.find(".//p0") is not None:
        raise CartridgeValidationError("Rule 4 violation: cartridge may not contain <p0>")

    cartridge_id = root.attrib.get("id", "").strip()
    version = root.attrib.get("version", "").strip()
    if not cartridge_id or not version:
        raise CartridgeValidationError("<cartridge> requires 'id' and 'version' attributes")

    p1_elem = _require_single(root, "p1")
    gated_elem = _require_single(root, "gated_regions")
    timetable_elem = _require_single(root, "timetable")
    lines_elem = _require_single(root, "authored_lines")

    # Parse gated regions & check Viewport Rule 5 (gated text never duplicated in P1).
    p1_bytes = canonicalize(p1_elem)
    gated_regions: list[GatedRegion] = []
    seen_region_ids: set[str] = set()
    for reg in gated_elem.findall("region"):
        reg_id = reg.attrib.get("id", "").strip()
        layer = reg.attrib.get("layer", "").strip()
        milestone = reg.attrib.get("gate_milestone", "").strip()
        if not reg_id or reg_id in seen_region_ids:
            raise CartridgeValidationError(f"missing or duplicate gated region id {reg_id!r}")
        if layer not in (LAYER_P2, LAYER_P3) or not milestone:
            raise CartridgeValidationError(
                f"region {reg_id!r} requires layer in ('P2','P3') and non-empty gate_milestone"
            )
        for text_chunk in reg.itertext():
            stripped = text_chunk.strip()
            if stripped and stripped.encode("utf-8") in p1_bytes:
                raise CartridgeValidationError(
                    f"Rule 5 violation: gated region {reg_id!r} text appears inside <p1>"
                )
        seen_region_ids.add(reg_id)
        gated_regions.append(
            GatedRegion(
                region_id=reg_id,
                layer=layer,
                gate_milestone=milestone,
                element=reg,
            )
        )

    # Parse Morpheus timetable (IANA `timezone` preferred; legacy `utc_offset` still accepted).
    tz_attr = timetable_elem.attrib.get("timezone", "").strip()
    utc_offset = timetable_elem.attrib.get("utc_offset", "").strip()
    if tz_attr:
        try:
            parse_timezone(tz_attr)
        except ClockError as exc:
            raise CartridgeValidationError(str(exc)) from exc
        tz_name = tz_attr
    elif utc_offset:
        try:
            parse_utc_offset(utc_offset)
        except ClockError as exc:
            raise CartridgeValidationError(str(exc)) from exc
        tz_name = utc_offset
    else:
        raise CartridgeValidationError(
            "<timetable> requires a 'timezone' (e.g. 'America/Los_Angeles') or legacy 'utc_offset' attribute"
        )

    bands: list[TimeBand] = []
    seen_bands: set[str] = set()
    for band_el in timetable_elem.findall("band"):
        band_id = band_el.attrib.get("id", "").strip()
        start_str = band_el.attrib.get("start", "").strip()
        end_str = band_el.attrib.get("end", "").strip()
        if not band_id or band_id in seen_bands:
            raise CartridgeValidationError(f"missing or duplicate band id {band_id!r}")
        try:
            start_min = parse_hhmm_minutes(start_str)
            end_min = parse_hhmm_minutes(end_str)
        except ClockError as exc:
            raise CartridgeValidationError(str(exc)) from exc
        seen_bands.add(band_id)
        bands.append(
            TimeBand(
                band_id=band_id,
                start_str=start_str,
                end_str=end_str,
                start_minutes=start_min,
                end_minutes=end_min,
                element=band_el,
            )
        )
    if not bands:
        raise CartridgeValidationError("<timetable> requires at least one <band>")
    try:
        validate_band_coverage(bands)
    except ClockError as exc:
        raise CartridgeValidationError(str(exc)) from exc

    # Parse authored fallback lines.
    authored_lines: dict[str, str] = {}
    for line_el in lines_elem.findall("line"):
        line_id = line_el.attrib.get("id", "").strip()
        if not line_id or line_id in authored_lines:
            raise CartridgeValidationError(f"invalid or duplicate authored line {line_id!r}")
        authored_lines[line_id] = (line_el.text or "").strip()

    if "fallback_reply" not in authored_lines:
        raise CartridgeValidationError("missing mandatory authored line 'fallback_reply'")

    return Cartridge(
        cartridge_id=cartridge_id,
        version=version,
        p1=p1_elem,
        gated_regions=tuple(gated_regions),
        timezone=tz_name,
        bands=tuple(bands),
        authored_lines=authored_lines,
        utc_offset=utc_offset,
        content_hash=region_hash(root),
    )


def check_tool_lines(cartridge: Cartridge, tool_names: Iterable[str]) -> None:
    """Verify cartridge `<tool name="...">` lines match the registered tool names."""
    cartridge_tools = {
        el.attrib["name"].strip()
        for el in cartridge.p1.findall(".//tool")
        if el.attrib.get("name", "").strip()
    }
    registered_tools = {name.strip() for name in tool_names if name.strip()}

    extra_in_cartridge = sorted(cartridge_tools - registered_tools)
    missing_from_cartridge = sorted(registered_tools - cartridge_tools)
    if not extra_in_cartridge and not missing_from_cartridge:
        return

    parts: list[str] = []
    if extra_in_cartridge:
        parts.append(
            "cartridge lists unregistered tool(s): " + ", ".join(extra_in_cartridge)
        )
    if missing_from_cartridge:
        parts.append(
            "registered tool(s) missing from cartridge: "
            + ", ".join(missing_from_cartridge)
        )
    raise CartridgeValidationError(
        "Cartridge tool lines do not match registered tools: " + "; ".join(parts) + "."
    )
