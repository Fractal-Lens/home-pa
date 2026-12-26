"""Builds the whole prompt for one turn, and stops the turn if a frozen layer changed unlogged.

- Fixed layer order: P0 (Kernel), P1 (Cartridge core), P2 (User), P3 (Session), P4 (Moving half)
- Frozen half = P0-P3 (byte-stable between authorized ledger events)
- Moving half = P4, ordered cold-to-hot for prompt-cache prefix stability:
  <recent_turns> (append-only completed history) -> <fields> -> <verdict> ->
  <turn_hash> (sliding per-turn integrity stamp) -> <player_input> (strictly last)

The eight layer rules. Code, errors, tests and decisions cite them by number:
1. The five layers keep fixed tags and a fixed order.
2. Each frozen layer changes only on its own kind of logged event (ADR-026 has the exception).
3. Address IDs, such as session IDs, never appear in text the harness builds.
4. Safety rules live in P0, and a cartridge cannot touch it.
5. Gated content never appears in P1.
6. A field lives in one layer only.
7. The person's new message is the last thing in P4, and never appears in P0-P3.
8. Every layer is written in the one house XML format.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone, tzinfo
import xml.etree.ElementTree as ET

from skein.canon import canonicalize, make_element, parse, region_hash
from skein.errors import SkeinIntegrityError
from skein.layers import (
    FROZEN_LAYERS,
    LAYER_ORDER,
    LAYER_P0,
    LAYER_P1,
    LAYER_P2,
    LAYER_P3,
    LAYER_P4,
    MOVING_LAYER,
)

_EXPECTED_TAGS: dict[str, str] = {
    LAYER_P0: "p0",
    LAYER_P1: "p1",
    LAYER_P2: "p2",
    LAYER_P3: "p3",
    LAYER_P4: "p4",
}


class ViewportInvariantError(SkeinIntegrityError, ValueError):
    """Raised when a viewport violates one of the layer rules."""


class TripwireError(SkeinIntegrityError):
    """Raised when a frozen layer (P0-P3) changes without an authorized ledger event."""


@dataclass(frozen=True)
class LayerBundle:
    """The five XML layer elements handed to viewport assembly."""

    p0: ET.Element
    p1: ET.Element
    p2: ET.Element
    p3: ET.Element
    p4: ET.Element

    def as_ordered_dict(self) -> dict[str, ET.Element]:
        return {
            "P0": self.p0,
            "P1": self.p1,
            "P2": self.p2,
            "P3": self.p3,
            "P4": self.p4,
        }


@dataclass(frozen=True)
class Viewport:
    """Assembled canonical viewport ready for the model boundary."""

    layers: dict[str, bytes]
    fingerprints: dict[str, str]
    frozen_half: bytes
    frozen_fingerprint: str
    moving_half: bytes


TurnItem = tuple[str, str] | tuple[str, str, str]


def _format_turn_at(raw_ts: str, local_tz: tzinfo | None = None) -> str:
    """Format a UTC ISO chronos_ts (or preformatted local timestamp) as `YYYY-MM-DD HH:MM`."""
    cleaned = raw_ts.strip()
    if not cleaned:
        return ""
    if "T" in cleaned or cleaned.endswith("Z"):
        iso = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            return cleaned
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        target_tz = local_tz if local_tz is not None else timezone.utc
        return dt.astimezone(target_tz).strftime("%Y-%m-%d %H:%M")
    return cleaned


def build_p4(
    *,
    fields: Mapping[str, str],
    verdict: str,
    recent_turns: Sequence[TurnItem],
    player_input: str,
    turn_hash: Mapping[str, str] | None = None,
    local_tz: tzinfo | None = None,
) -> ET.Element:
    """Build P4 ordered for prefix stability: rolling history first, hash below, input last."""
    turn_elems: list[ET.Element] = []
    for item in recent_turns:
        if len(item) == 2:
            role, text = item
            ts = ""
        elif len(item) == 3:
            role, text, ts = item
        else:
            raise ValueError(f"recent_turns item must have 2 or 3 elements, got {len(item)}")
        attrib: dict[str, str] = {"role": role}
        at_str = _format_turn_at(ts, local_tz) if isinstance(ts, str) and ts else ""
        if at_str:
            attrib["at"] = at_str
        turn_elems.append(make_element("turn", text=text, attrib=attrib))
    field_elems = [
        make_element("field", text=str(fields[name]), attrib={"name": name})
        for name in sorted(fields)
    ]
    children: list[ET.Element] = [
        make_element("recent_turns", children=turn_elems),
        make_element("fields", children=field_elems),
        make_element("verdict", text=verdict),
    ]
    if turn_hash is not None:
        children.append(
            make_element(
                "turn_hash",
                attrib={k: str(turn_hash[k]) for k in sorted(turn_hash)},
            )
        )
    children.append(make_element("player_input", text=player_input))
    return make_element("p4", children=children)


def read_turn_hash(p4: ET.Element | bytes) -> dict[str, str] | None:
    """Read the sliding `<turn_hash>` stamp from its canonical slot right above `<player_input>`."""
    elem = parse(p4) if isinstance(p4, bytes) else p4
    children = list(elem)
    if len(children) >= 2 and children[-1].tag == "player_input" and children[-2].tag == "turn_hash":
        return dict(children[-2].attrib)
    return None


def assemble_viewport(
    bundle: LayerBundle,
    *,
    forbidden_ids: Iterable[str] = (),
) -> Viewport:
    """Validate layer rules 1, 3, 6, 7 and 8, and emit canonical bytes & fingerprints."""
    ordered = bundle.as_ordered_dict()

    # Rule 1: Fixed layer tags & order.
    for layer_name in LAYER_ORDER:
        elem = ordered[layer_name]
        expected_tag = _EXPECTED_TAGS[layer_name]
        if elem.tag != expected_tag:
            raise ViewportInvariantError(
                f"Rule 1 violation: {layer_name} root tag must be <{expected_tag}>, got <{elem.tag}>"
            )

    # Rule 7 & per-turn hash isolation: neither <player_input> nor <turn_hash> may appear in P0-P3.
    for layer_name in FROZEN_LAYERS:
        if ordered[layer_name].find(".//player_input") is not None:
            raise ViewportInvariantError(
                f"Rule 7 violation: <player_input> cannot appear in frozen layer {layer_name}"
            )
        if ordered[layer_name].find(".//turn_hash") is not None:
            raise ViewportInvariantError(
                f"Rule 1 violation: <turn_hash> cannot appear in frozen layer {layer_name}"
            )

    p4_children = list(bundle.p4)
    if not p4_children or p4_children[-1].tag != "player_input":
        raise ViewportInvariantError(
            "Rule 7 violation: <player_input> must be the final child of <p4>"
        )

    # Enforce <turn_hash> placement strictly below <recent_turns> and immediately above <player_input>.
    turn_hash_indices = [idx for idx, child in enumerate(p4_children) if child.tag == "turn_hash"]
    if len(turn_hash_indices) > 1:
        raise ViewportInvariantError("Only one <turn_hash> block may appear in <p4>")
    if turn_hash_indices:
        th_idx = turn_hash_indices[0]
        if th_idx != len(p4_children) - 2:
            raise ViewportInvariantError(
                "<turn_hash> must sit immediately above <player_input> in <p4>"
            )
        recent_indices = [idx for idx, child in enumerate(p4_children) if child.tag == "recent_turns"]
        if recent_indices and th_idx <= recent_indices[0]:
            raise ViewportInvariantError(
                "<turn_hash> must sit strictly below <recent_turns> in <p4>"
            )

    # Rule 6: One field, one layer (no duplicate <field name="..."> across layers).
    seen_fields: dict[str, str] = {}
    for layer_name in LAYER_ORDER:
        for field_elem in ordered[layer_name].iter("field"):
            field_name = field_elem.attrib.get("name")
            if not field_name:
                continue
            prev_layer = seen_fields.get(field_name)
            if prev_layer is not None and prev_layer != layer_name:
                raise ViewportInvariantError(
                    f"Rule 6 violation: field '{field_name}' appears in both {prev_layer} and {layer_name}"
                )
            seen_fields[field_name] = layer_name

    # Serialize each layer in exact house XML form (Rule 8).
    layers_bytes: dict[str, bytes] = {}
    fingerprints: dict[str, str] = {}
    for layer_name in LAYER_ORDER:
        elem = ordered[layer_name]
        layers_bytes[layer_name] = canonicalize(elem)
        fingerprints[layer_name] = region_hash(elem)

    # Wrap P0-P3 in a single canonical <frozen_half> root element so both halves
    # are valid standalone house XML documents for the model wire boundary.
    frozen_elem = make_element(
        "frozen_half",
        children=[bundle.p0, bundle.p1, bundle.p2, bundle.p3],
    )
    frozen_half = canonicalize(frozen_elem)
    frozen_fingerprint = region_hash(frozen_elem)
    moving_half = layers_bytes[MOVING_LAYER]

    # Verify that any stamped <turn_hash frozen="..."> matches the freshly computed P0-P3 hash.
    stamped = read_turn_hash(bundle.p4)
    if stamped is not None and "frozen" in stamped and stamped["frozen"] != frozen_fingerprint:
        raise ViewportInvariantError(
            f"<turn_hash> frozen fingerprint mismatch: stamped {stamped['frozen']!r} "
            f"!= computed {frozen_fingerprint!r}"
        )

    # Rule 3: Address IDs (session_id, user_id, phone numbers) never appear in harness-built content.
    # Covers P0-P3 completely plus all harness-built children/attributes of P4 (fields, verdict,
    # turn_hash, etc.), excluding conversational chat text (<recent_turns> and <player_input>) so
    # ordinary words in user or model prose can never lock a session (Promise P2).
    forbidden_bytes = [
        (raw_id, raw_id.encode("utf-8")) for raw_id in forbidden_ids if raw_id
    ]
    if forbidden_bytes:
        for layer_name in FROZEN_LAYERS:
            payload = layers_bytes[layer_name]
            for raw_id, needle in forbidden_bytes:
                if needle in payload:
                    raise ViewportInvariantError(
                        f"Rule 3 violation: address id '{raw_id}' leaked into {layer_name}"
                    )
        p4_harness_parts = [canonicalize(make_element("p4", attrib=bundle.p4.attrib))]
        p4_harness_parts.extend(
            canonicalize(child)
            for child in bundle.p4
            if child.tag not in ("recent_turns", "player_input")
        )
        p4_harness_payload = b"".join(p4_harness_parts)
        for raw_id, needle in forbidden_bytes:
            if needle in p4_harness_payload:
                raise ViewportInvariantError(
                    f"Rule 3 violation: address id '{raw_id}' leaked into {MOVING_LAYER}"
                )

    return Viewport(
        layers=layers_bytes,
        fingerprints=fingerprints,
        frozen_half=frozen_half,
        frozen_fingerprint=frozen_fingerprint,
        moving_half=moving_half,
    )


def verify_frozen_layers(
    *,
    previous: Mapping[str, str],
    current: Mapping[str, str],
    authorized_layers: frozenset[str],
) -> None:
    """The tripwire (layer rule 2): halt before any reply if P0-P3 changed without authorization."""
    for layer_name in FROZEN_LAYERS:
        prev_fp = previous.get(layer_name)
        curr_fp = current.get(layer_name)
        if prev_fp != curr_fp and layer_name not in authorized_layers:
            raise TripwireError(
                f"Frozen layer {layer_name} changed without a matching ledger event "
                f"(was {prev_fp!r}, now {curr_fp!r})"
            )
