"""Runs one turn, from a person's message to the saved reply.

The seven steps of `run_turn`:
1. Check the message. A bad one is turned away, and the ledger doesn't move.
2. Replay the event ledger -> SessionState (the history, the lists and the milestones).
3. Find the Chronos & Morpheus time band, logging a `scene_change` if it shifted.
4. Build the P0-P4 viewport: the frozen P0-P3, then P4 with the history and the message.
5. Run the tripwire, before any model call or reply.
6. Call the NarratorSeat, or use the cartridge's own fallback line when there isn't one.
7. Save the turn at once: the message, the reply and each layer's fingerprint.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
import hashlib
import json
from typing import Any, Protocol
import xml.etree.ElementTree as ET

from skein.canon import canonicalize, make_element, region_hash
from skein.cartridge import Cartridge
from skein.clocks import parse_timezone, resolve_band
from skein.ingress import (
    IngressError,
    normalize,
    scrub_reply_text,
    strip_stray_reply_tags,
)
import skein.kernel as _kernel
from skein.layers import LAYER_P2, LAYER_P3
from skein.ledger import (
    GENESIS_HASH,
    LedgerEntry,
    LedgerStore,
    authorized_layers_from_events,
    compute_entry_hash,
    default_hash_recipe,
    verify_chain,
)
from skein.raw_pile import (
    collect_raw_refs,
    externalize_payload,
    hydrate_entries,
)
from skein.receipts import NOTHING_SAVED, turn_receipts, turns_with_lists
from skein.tools.notes import InMemoryNotesStore, apply_note_entry, note_key
from skein.tools.registry import ToolRegistry
from skein.viewport import (
    LayerBundle,
    Viewport,
    _format_turn_at,
    assemble_viewport,
    build_p4,
    verify_frozen_layers,
)


class NarratorSeat(Protocol):
    """Port for the reply-generating model seat (adapters/openai_seat.py connects it to OpenAI)."""

    def narrate(self, viewport: Viewport) -> str: ...


@dataclass(frozen=True)
class CommittedTurn:
    """One committed prompt-and-reply exchange stored per turn in SessionState."""

    player_input: str
    emission: str
    chronos_ts: str


@dataclass(frozen=True)
class SessionState:
    """Deterministic conversation state folded strictly by replaying the ledger."""

    turns: int = 0
    harness_version: str | None = None
    harness_hash: str | None = None
    cartridge_version: str | None = None
    cartridge_hash: str | None = None
    active_band_id: str | None = None
    milestones: frozenset[str] = frozenset()
    recent_history: tuple[CommittedTurn, ...] = ()
    last_turn_ts: str | None = None
    notes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    last_fingerprints: dict[str, str] | None = None
    last_fingerprint_seq: int = 0

    @property
    def recent_turns(self) -> tuple[tuple[str, str, str], ...]:
        """Flattened `(role, text, chronos_ts)` view over `recent_history`."""
        flat: list[tuple[str, str, str]] = []
        for turn in self.recent_history:
            if turn.player_input:
                flat.append(("user", turn.player_input, turn.chronos_ts))
            if turn.emission:
                flat.append(("assistant", turn.emission, turn.chronos_ts))
        return tuple(flat)


@dataclass(frozen=True)
class TurnOutcome:
    """Immutable result of one prompt-and-reply turn through the Skein harness."""

    verdict: str  # "commit" | "ingress_error" | "model_error"
    emission: str
    viewport: Viewport | None
    state: SessionState
    receipts: tuple[str, ...] = ()


_WEEKDAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_utc(raw_ts: str) -> datetime:
    cleaned = raw_ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_local_time_12h(local_dt: datetime) -> str:
    ampm = "AM" if local_dt.hour < 12 else "PM"
    hour_12 = local_dt.hour % 12 or 12
    return f"{hour_12}:{local_dt.minute:02d} {ampm}"


def _format_since_last_message(last_turn_ts: str | None, now_utc: datetime) -> str:
    if not last_turn_ts:
        return "first message"
    try:
        last_dt = _parse_iso_utc(last_turn_ts)
    except ValueError:
        return "first message"
    curr_utc = (
        now_utc.astimezone(timezone.utc)
        if now_utc.tzinfo is not None
        else now_utc.replace(tzinfo=timezone.utc)
    )
    elapsed_seconds = max(0.0, (curr_utc - last_dt).total_seconds())
    if elapsed_seconds < 60:
        return "under a minute"
    if elapsed_seconds < 3600:
        minutes = int(elapsed_seconds // 60)
        return "1 minute" if minutes == 1 else f"{minutes} minutes"
    if elapsed_seconds < 48 * 3600:
        hours = int(elapsed_seconds // 3600)
        return "1 hour" if hours == 1 else f"{hours} hours"
    days = int(elapsed_seconds // 86400)
    return f"{days} days"


def turn_token_size(turn: CommittedTurn, local_tz: tzinfo) -> int:
    """Return `ceil(bytes of canonical <turn> XML / 4)` for one committed turn."""
    total_bytes = 0
    at_str = _format_turn_at(turn.chronos_ts, local_tz) if turn.chronos_ts else ""
    for role, text in (("user", turn.player_input), ("assistant", turn.emission)):
        if not text:
            continue
        attrib: dict[str, str] = {"role": role}
        if at_str:
            attrib["at"] = at_str
        total_bytes += len(canonicalize(make_element("turn", text=text, attrib=attrib)))
    return (total_bytes + 3) // 4


def select_history_window(
    committed_turns: Sequence[CommittedTurn],
    *,
    total_turns: int,
    max_turns: int,
    evict_chunk: int,
    max_history_tokens: int,
    local_tz: tzinfo,
) -> tuple[CommittedTurn, ...]:
    """Pure window function over committed turns (`T = total_turns`).

    a. `start` = smallest multiple of `evict_chunk` where `T - start <= max_turns`.
    b. While `turns[start:]` exceeds `max_history_tokens` and `start + evict_chunk < T`,
       add `evict_chunk` to `start`.
    c. If still over the cap, drop single oldest turns until it fits, always keeping
       the newest turn.
    """
    t_count = total_turns
    if t_count <= 0 or not committed_turns:
        return ()

    offset = t_count - len(committed_turns)
    if offset < 0:
        raise ValueError("total_turns cannot be less than len(committed_turns)")

    if t_count <= max_turns:
        start = 0
    else:
        start = ((t_count - max_turns + evict_chunk - 1) // evict_chunk) * evict_chunk
    if start < offset:
        start = offset
    if start >= t_count:
        start = t_count - 1

    sizes = [
        turn_token_size(committed_turns[idx - offset], local_tz)
        for idx in range(start, t_count)
    ]
    window_tokens = sum(sizes)
    rel = 0

    while window_tokens > max_history_tokens and start + evict_chunk < t_count:
        window_tokens -= sum(sizes[rel : rel + evict_chunk])
        rel += evict_chunk
        start += evict_chunk

    while window_tokens > max_history_tokens and start < t_count - 1:
        window_tokens -= sizes[rel]
        rel += 1
        start += 1

    return tuple(committed_turns[start - offset :])


def _make_reducer(keep_turns: int):
    max_kept = max(1, keep_turns)

    def _reduce(state: SessionState, entry: LedgerEntry) -> SessionState:
        milestones = set(state.milestones)
        recent = list(state.recent_history)
        last_turn_ts = state.last_turn_ts
        list_display: dict[str, str] = {}
        items_by_list: dict[str, dict[str, str]] = {}
        for lname, litems in state.notes.items():
            lk = note_key(lname)
            if not lk:
                continue
            list_display[lk] = lname
            items_by_list[lk] = {note_key(it): it for it in litems if note_key(it)}
        turns = state.turns
        harness_ver = state.harness_version
        harness_hash = state.harness_hash
        cartridge_ver = state.cartridge_version
        cartridge_hash = state.cartridge_hash
        band_id = state.active_band_id
        last_fps = state.last_fingerprints
        last_fp_seq = state.last_fingerprint_seq

        etype = entry.event_type
        payload = entry.payload

        if etype == "harness_release" and "version" in payload:
            harness_ver = str(payload["version"])
            raw_kh = payload.get("kernel_hash")
            harness_hash = str(raw_kh) if raw_kh else None
        elif etype == "cartridge_release" and "version" in payload:
            cartridge_ver = str(payload["version"])
            raw_ch = payload.get("cartridge_hash")
            cartridge_hash = str(raw_ch) if raw_ch else None
        elif etype == "scene_change" and "band" in payload:
            band_id = str(payload["band"])
        elif etype == "milestone" and "milestone" in payload:
            milestones.add(str(payload["milestone"]))
        elif etype in ("tool_call", "notes_import"):
            apply_note_entry(list_display, items_by_list, entry)
        elif etype == "turn_committed":
            turns += 1
            last_turn_ts = entry.chronos_ts
            u_txt = str(payload.get("player_input", ""))
            a_txt = strip_stray_reply_tags(str(payload.get("emission", "")))
            recent.append(
                CommittedTurn(
                    player_input=u_txt,
                    emission=a_txt,
                    chronos_ts=entry.chronos_ts,
                )
            )
            recent = recent[-max_kept:]
        elif etype == "raw_removed":
            # Tombstone event: recorded in the chain, ignored for SessionState.
            pass

        if entry.layer_fingerprints:
            last_fps = dict(entry.layer_fingerprints)
            last_fp_seq = entry.seq

        return SessionState(
            turns=turns,
            harness_version=harness_ver,
            harness_hash=harness_hash,
            cartridge_version=cartridge_ver,
            cartridge_hash=cartridge_hash,
            active_band_id=band_id,
            milestones=frozenset(milestones),
            recent_history=tuple(recent),
            last_turn_ts=last_turn_ts,
            notes={
                list_display[lk]: tuple(items_by_list[lk].values())
                for lk in sorted(items_by_list)
            },
            last_fingerprints=last_fps,
            last_fingerprint_seq=last_fp_seq,
        )

    return _reduce


class _RecordingToolRegistry:
    """Wraps a ToolRegistry during `run_turn` to stage `tool_call` events atomically in memory.

    Note tools (`save_note`, `get_notes`, `remove_note`) run against a temporary
    in-memory overlay rebuilt from `state.notes`, so multi-round tool loops see
    their own updates immediately while failed turns leave the ledger 100%
    untouched.
    """

    def __init__(
        self,
        inner: ToolRegistry,
        staged_events: list[tuple[str, dict[str, Any]]],
        notes_overlay: InMemoryNotesStore,
    ) -> None:
        self._inner = inner
        self._staged_events = staged_events
        self._notes_overlay = notes_overlay

    def list_tools(self) -> tuple[str, ...]:
        return self._inner.list_tools()

    def list_specs(self):  # type: ignore[no-untyped-def]
        return self._inner.list_specs()

    def get(self, name: str):  # type: ignore[no-untyped-def]
        return self._inner.get(name)

    def openai_schemas(self) -> list[dict[str, Any]]:
        return self._inner.openai_schemas()

    def execute(self, name: str, arguments: Mapping[str, Any] | str) -> dict[str, Any]:
        parsed_inputs: Any
        parsed_ok = False
        if isinstance(arguments, str):
            try:
                parsed_inputs = json.loads(arguments) if arguments.strip() else {}
                parsed_ok = isinstance(parsed_inputs, dict)
            except json.JSONDecodeError:
                parsed_inputs = {"raw": arguments}
        elif isinstance(arguments, Mapping):
            parsed_inputs = dict(arguments)
            parsed_ok = True
        else:
            parsed_inputs = {"raw": str(arguments)}

        if (
            parsed_ok
            and name in ("save_note", "get_notes", "remove_note")
            and self._inner.get(name) is not None
        ):
            if name == "save_note":
                result = self._notes_overlay.save_note(
                    str(parsed_inputs.get("list_name", "")),
                    str(parsed_inputs.get("item", "")),
                )
            elif name == "get_notes":
                raw_name = parsed_inputs.get("list_name")
                list_name = str(raw_name) if isinstance(raw_name, str) and raw_name.strip() else None
                result = self._notes_overlay.get_notes(list_name)
            else:
                result = self._notes_overlay.remove_note(
                    str(parsed_inputs.get("list_name", "")),
                    str(parsed_inputs.get("item", "")),
                )
        else:
            result = self._inner.execute(name, arguments)

        result_json = json.dumps(
            result, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        result_hash = f"sha256:{hashlib.sha256(result_json.encode('utf-8')).hexdigest()}"
        self._staged_events.append(
            (
                "tool_call",
                {
                    "name": name,
                    "inputs": parsed_inputs,
                    "result": result,
                    "result_hash": result_hash,
                },
            )
        )
        return result


class SkeinEngine:
    """Stateful prompt-and-reply harness built on the five viewport layers."""

    def __init__(
        self,
        cartridge: Cartridge,
        ledger: LedgerStore,
        *,
        narrator_seat: NarratorSeat | None = None,
        tool_registry: ToolRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
        max_turns: int = 30,
        evict_chunk: int = 10,
        max_history_tokens: int = 30000,
    ) -> None:
        if max_turns < 1:
            raise ValueError("max_turns must be >= 1")
        if evict_chunk < 1:
            raise ValueError("evict_chunk must be >= 1")
        if evict_chunk > max_turns:
            raise ValueError("evict_chunk must be <= max_turns")
        if max_history_tokens < 1:
            raise ValueError("max_history_tokens must be >= 1")

        self.cartridge = cartridge
        self.ledger = ledger
        self.narrator_seat = narrator_seat
        self.tool_registry = tool_registry
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._local_tz = parse_timezone(cartridge.timezone)
        self._max_turns = max_turns
        self._evict_chunk = evict_chunk
        self._max_history_tokens = max_history_tokens
        self._reducer = _make_reducer(self._max_turns + self._evict_chunk)

    def replay_state(self, session_id: str) -> tuple[list[LedgerEntry], SessionState]:
        stored = sorted(self.ledger.read_all(session_id), key=lambda item: item.seq)
        verify_chain(stored)
        refs = collect_raw_refs(stored)
        raw_map = self.ledger.read_raw(refs) if refs else {}
        hydrated = hydrate_entries(stored, raw_map)
        state = SessionState()
        for entry in hydrated:
            state = self._reducer(state, entry)
        return hydrated, state

    def unlock_milestone(
        self,
        session_id: str,
        milestone: str,
        *,
        now_utc: datetime | None = None,
    ) -> LedgerEntry:
        """Record an authorized ledger milestone unlocking gated P2/P3 regions."""
        ts_dt = now_utc or self._clock()
        return self.ledger.append(
            session_id,
            "milestone",
            {"milestone": milestone},
            chronos_ts=_iso_utc(ts_dt),
        )

    def record_harness_release(
        self,
        session_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> LedgerEntry:
        """Record an authorized harness_release event allowing P0 to update cleanly."""
        ts_dt = now_utc or self._clock()
        kernel_hash = region_hash(_kernel.build_p0_kernel("narrator"))
        return self.ledger.append(
            session_id,
            "harness_release",
            {
                "version": _kernel.KERNEL_VERSION,
                "kernel_hash": kernel_hash,
            },
            chronos_ts=_iso_utc(ts_dt),
        )

    def record_cartridge_release(
        self,
        session_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> LedgerEntry:
        """Record an authorized cartridge_release event allowing P1-P3 to update cleanly."""
        ts_dt = now_utc or self._clock()
        payload: dict[str, Any] = {
            "cartridge_id": self.cartridge.cartridge_id,
            "version": self.cartridge.version,
        }
        if self.cartridge.content_hash:
            payload["cartridge_hash"] = self.cartridge.content_hash
        return self.ledger.append(
            session_id,
            "cartridge_release",
            payload,
            chronos_ts=_iso_utc(ts_dt),
        )

    def ensure_startup_releases(
        self,
        session_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> list[LedgerEntry]:
        """Startup gate for app.py and chat.py (Promises P2 & P14).

        - Refuses startup if `session_id` appears anywhere in frozen P0-P3 text.
        - Refuses startup if `blueprint.xml` or `skein/kernel.py` content changed
          while its version stayed equal to the last version recorded in the ledger.
        - Logs `cartridge_release` / `harness_release` when versions were properly
          bumped. Does not run inside `run_turn()`, so the tripwire still halts on unlogged changes.
        """
        sid_clean = session_id.strip()
        if not sid_clean:
            raise ValueError("Configured session ID must be non-empty.")

        # Promise P2: check that the configured session ID never appears in any frozen P0-P3 bytes.
        sid_needle = sid_clean.encode("utf-8")
        frozen_candidates: list[tuple[str, bytes]] = [
            ("P0", canonicalize(_kernel.build_p0_kernel("narrator"))),
            ("P1", canonicalize(self.cartridge.p1)),
            (
                "P2",
                canonicalize(
                    make_element("user_base", attrib={"cartridge": self.cartridge.cartridge_id})
                ),
            ),
        ]
        for reg in self.cartridge.gated_regions:
            frozen_candidates.append((reg.layer, canonicalize(reg.element)))
        for band in self.cartridge.bands:
            frozen_candidates.append(("P3", canonicalize(band.element)))
        for layer_name, payload_bytes in frozen_candidates:
            if sid_needle in payload_bytes:
                raise ValueError(
                    f"Configured session ID {sid_clean!r} appears inside frozen {layer_name} text. "
                    "Choose a different --session ID and restart."
                )

        entries, state = self.replay_state(session_id)
        if not entries:
            return []

        logged: list[LedgerEntry] = []

        # 1. Check cartridge content vs. recorded version.
        curr_cart_ver = self.cartridge.version
        if state.cartridge_version == curr_cart_ver:
            cart_changed = False
            if state.cartridge_hash is not None and self.cartridge.content_hash:
                cart_changed = self.cartridge.content_hash != state.cartridge_hash
            elif state.last_fingerprints and "P1" in state.last_fingerprints:
                cart_changed = region_hash(self.cartridge.p1) != state.last_fingerprints["P1"]
            if cart_changed:
                raise ValueError(
                    "blueprint.xml changed but its version didn't. "
                    "Bump version= in cartridges/pa_v1/blueprint.xml and restart."
                )
        elif state.turns > 0 or state.cartridge_version is not None:
            logged.append(self.record_cartridge_release(session_id, now_utc=now_utc))

        # 2. Check kernel text vs. recorded KERNEL_VERSION.
        curr_kernel_ver = _kernel.KERNEL_VERSION
        curr_p0_fp = region_hash(_kernel.build_p0_kernel("narrator"))
        if state.harness_version == curr_kernel_ver:
            recorded_p0 = (
                state.harness_hash
                if state.harness_hash is not None
                else (state.last_fingerprints.get("P0") if state.last_fingerprints else None)
            )
            if recorded_p0 is not None and curr_p0_fp != recorded_p0:
                raise ValueError(
                    "skein/kernel.py changed but KERNEL_VERSION didn't. "
                    "Bump KERNEL_VERSION in skein/kernel.py and restart."
                )
        elif state.turns > 0 or state.harness_version is not None:
            logged.append(self.record_harness_release(session_id, now_utc=now_utc))

        return logged

    def _build_viewport(
        self,
        *,
        session_id: str,
        state: SessionState,
        player_input: str,
        ledger_head_hash: str | None = None,
        now_utc: datetime | None = None,
    ) -> Viewport:
        p0 = _kernel.build_p0_kernel("narrator")
        p1 = copy.deepcopy(self.cartridge.p1)

        # P2: Base user layer + gated P2 regions whose milestone is committed in ledger.
        p2_children: list[ET.Element] = [
            make_element("user_base", attrib={"cartridge": self.cartridge.cartridge_id})
        ]
        for reg in self.cartridge.gated_regions:
            if reg.layer == LAYER_P2 and reg.gate_milestone in state.milestones:
                p2_children.append(copy.deepcopy(reg.element))
        p2 = make_element("p2", children=p2_children)

        # P3: Active Morpheus time band ONLY (inactive bands never load).
        band_obj = next(
            b for b in self.cartridge.bands if b.band_id == state.active_band_id
        )
        p3_children: list[ET.Element] = [copy.deepcopy(band_obj.element)]
        for reg in self.cartridge.gated_regions:
            if reg.layer == LAYER_P3 and reg.gate_milestone in state.milestones:
                p3_children.append(copy.deepcopy(reg.element))
        p3 = make_element("p3", children=p3_children)

        # Compute frozen half hash and read current ledger head so the sliding
        # <turn_hash> sits strictly below <recent_turns> and right above <player_input>.
        frozen_preview = make_element("frozen_half", children=[p0, p1, p2, p3])
        frozen_fp = region_hash(frozen_preview)
        if ledger_head_hash is None:
            head_entry = self.ledger.head(session_id)
            ledger_head_hash = head_entry.entry_hash if head_entry is not None else GENESIS_HASH

        # P4: Rolling history first, volatile fields (including exact window metadata for Promise P11
        # and current local date/time/elapsed fields for Promise P29) + verdict + sliding turn_hash
        # below, player_input last. Keeping volatile fields below </recent_turns> preserves
        # byte-for-byte KV-cache prefix stability across turns.
        raw_now = now_utc if now_utc is not None else self._clock()
        curr_utc = (
            raw_now.astimezone(timezone.utc)
            if raw_now.tzinfo is not None
            else raw_now.replace(tzinfo=timezone.utc)
        )
        local_now = curr_utc.astimezone(self._local_tz)
        total_turns = state.turns
        window_turns = select_history_window(
            state.recent_history,
            total_turns=total_turns,
            max_turns=self._max_turns,
            evict_chunk=self._evict_chunk,
            max_history_tokens=self._max_history_tokens,
            local_tz=self._local_tz,
        )
        p4_recent_turns: list[tuple[str, str, str]] = []
        for turn in window_turns:
            if turn.player_input:
                p4_recent_turns.append(("user", turn.player_input, turn.chronos_ts))
            if turn.emission:
                p4_recent_turns.append(("assistant", turn.emission, turn.chronos_ts))
        shown_turns = len(window_turns)
        omitted_turns = max(0, total_turns - shown_turns)
        p4 = build_p4(
            fields={
                "turn": str(state.turns + 1),
                "history_total_turns": str(total_turns),
                "history_shown_turns": str(shown_turns),
                "history_omitted_turns": str(omitted_turns),
                "now_local_date": local_now.strftime("%Y-%m-%d"),
                "now_weekday": _WEEKDAYS[local_now.weekday()],
                "now_local_time": _format_local_time_12h(local_now),
                "timezone": self.cartridge.timezone,
                "since_last_message": _format_since_last_message(state.last_turn_ts, curr_utc),
            },
            verdict="reply",
            recent_turns=p4_recent_turns,
            player_input=player_input,
            turn_hash={
                "frozen": frozen_fp,
                "ledger_head": ledger_head_hash,
            },
            local_tz=self._local_tz,
        )

        return assemble_viewport(
            LayerBundle(p0=p0, p1=p1, p2=p2, p3=p3, p4=p4),
            forbidden_ids=(session_id,),
        )

    def preview_viewport(
        self,
        session_id: str,
        *,
        player_input: str = "",
        now_utc: datetime | None = None,
    ) -> tuple[SessionState, Viewport]:
        """Read-only viewport snapshot for diagnostics without mutating the ledger."""
        _, state = self.replay_state(session_id)
        ts_dt = now_utc or self._clock()
        band_id = state.active_band_id
        if band_id is None:
            band_id = resolve_band(self.cartridge.bands, ts_dt, self._local_tz).band_id
            preview_state = SessionState(
                turns=state.turns,
                harness_version=state.harness_version,
                harness_hash=state.harness_hash,
                cartridge_version=state.cartridge_version,
                cartridge_hash=state.cartridge_hash,
                active_band_id=band_id,
                milestones=state.milestones,
                recent_history=state.recent_history,
                last_turn_ts=state.last_turn_ts,
                notes=state.notes,
                last_fingerprints=state.last_fingerprints,
                last_fingerprint_seq=state.last_fingerprint_seq,
            )
        else:
            preview_state = state

        vp = self._build_viewport(
            session_id=session_id,
            state=preview_state,
            player_input=player_input,
            now_utc=ts_dt,
        )
        return preview_state, vp

    def run_turn(
        self,
        session_id: str,
        raw_input: str,
        *,
        now_utc: datetime | None = None,
        message_id: str | None = None,
    ) -> TurnOutcome:
        """Execute one stateful prompt-and-reply turn for `session_id`."""
        ts_dt = now_utc or self._clock()
        ts_iso = _iso_utc(ts_dt)
        clean_msg_id = message_id.strip() if isinstance(message_id, str) and message_id.strip() else None

        # 1. Ingress trust boundary (invalid input never advances turn or ledger).
        try:
            clean_input = normalize(raw_input)
        except IngressError as exc:
            _, state = self.replay_state(session_id)
            return TurnOutcome(
                verdict="ingress_error",
                emission=str(exc),
                viewport=None,
                state=state,
            )

        # 2. Replay ledger & capture prior frozen-layer baseline.
        entries, state = self.replay_state(session_id)

        # 2.0. Promise P21: if this message_id was already committed, return its saved reply
        # immediately without calling the model or billing twice.
        if clean_msg_id is not None:
            for tc_entries, existing, turn_lists in turns_with_lists(entries):
                if existing.payload.get("message_id") == clean_msg_id:
                    return TurnOutcome(
                        verdict="commit",
                        emission=strip_stray_reply_tags(
                            str(existing.payload.get("emission", ""))
                        ),
                        viewport=None,
                        state=state,
                        receipts=turn_receipts(tc_entries, existing, turn_lists),
                    )

        prior_fps = state.last_fingerprints
        prior_fp_seq = state.last_fingerprint_seq

        # Stage pre-turn events (initial releases, kernel upgrade, band shift) in memory so
        # a failed or empty model reply leaves the ledger completely untouched (Promise P16),
        # while flushing them before any tool_call or turn_committed preserves exact seq & hashes.
        pending_specs: list[tuple[str, dict[str, Any]]] = []
        current_kernel_version = _kernel.KERNEL_VERSION
        current_kernel_hash = region_hash(_kernel.build_p0_kernel("narrator"))
        if not entries:
            # 2a. Promise P4: Record initial harness + cartridge releases at session start.
            pending_specs.append(
                (
                    "harness_release",
                    {
                        "version": current_kernel_version,
                        "kernel_hash": current_kernel_hash,
                    },
                )
            )
            cart_payload: dict[str, Any] = {
                "cartridge_id": self.cartridge.cartridge_id,
                "version": self.cartridge.version,
            }
            if self.cartridge.content_hash:
                cart_payload["cartridge_hash"] = self.cartridge.content_hash
            pending_specs.append(("cartridge_release", cart_payload))
        elif state.turns > 0 and state.harness_version != current_kernel_version:
            # 2b. Promise P3: Auto-log harness_release when KERNEL_VERSION upgrades.
            pending_specs.append(
                (
                    "harness_release",
                    {
                        "version": current_kernel_version,
                        "kernel_hash": current_kernel_hash,
                    },
                )
            )

        # 3. Resolve Chronos/Morpheus active band; stage scene_change if it shifted.
        active_band = resolve_band(self.cartridge.bands, ts_dt, self._local_tz)
        if state.active_band_id != active_band.band_id:
            pending_specs.append(("scene_change", {"band": active_band.band_id}))

        # Project exact virtual entries, state, and head hash for viewport & Tripwire.
        staged_entries: list[LedgerEntry] = []
        next_seq = entries[-1].seq + 1 if entries else 1
        prev_hash = entries[-1].entry_hash if entries else GENESIS_HASH
        recipe = default_hash_recipe()
        for etype, epayload in pending_specs:
            ehash = compute_entry_hash(
                session_id=session_id,
                seq=next_seq,
                chronos_ts=ts_iso,
                event_type=etype,
                payload=epayload,
                prev_hash=prev_hash,
                layer_fingerprints={},
                hash_recipe=recipe,
            )
            staged_entries.append(
                LedgerEntry(
                    session_id=session_id,
                    seq=next_seq,
                    chronos_ts=ts_iso,
                    event_type=etype,
                    payload=dict(epayload),
                    prev_hash=prev_hash,
                    entry_hash=ehash,
                    layer_fingerprints={},
                    hash_recipe=dict(recipe),
                )
            )
            prev_hash = ehash
            next_seq += 1

        effective_entries = [*entries, *staged_entries]
        effective_state = state
        for staged in staged_entries:
            effective_state = self._reducer(effective_state, staged)

        # 4. Assemble canonical P0-P4 viewport.
        vp = self._build_viewport(
            session_id=session_id,
            state=effective_state,
            player_input=clean_input,
            ledger_head_hash=prev_hash,
            now_utc=ts_dt,
        )

        # 5. Tripwire: verify P0-P3 before any model call or reply.
        if prior_fps is not None:
            recent_events = [e for e in effective_entries if e.seq > prior_fp_seq]
            authorized = authorized_layers_from_events(recent_events)
            verify_frozen_layers(
                previous=prior_fps,
                current=vp.fingerprints,
                authorized_layers=authorized,
            )

        # 6. Generate reply via NarratorSeat (with optional local tool loop) or authored fallback.
        #    All pending releases, scene_change, and tool_call events stay staged in memory
        #    until the model produces a valid reply; failed turns leave the ledger untouched.
        fallback = self.cartridge.authored_lines["fallback_reply"]
        if self.narrator_seat is not None:
            if self.tool_registry is not None and hasattr(self.narrator_seat, "narrate_with_tools"):
                notes_overlay = InMemoryNotesStore(effective_state.notes)
                recording_tools = _RecordingToolRegistry(
                    self.tool_registry,
                    pending_specs,
                    notes_overlay,
                )
                raw_reply = self.narrator_seat.narrate_with_tools(vp, recording_tools)  # type: ignore[attr-defined]
            else:
                raw_reply = self.narrator_seat.narrate(vp)
            cleaned_reply = (
                scrub_reply_text(raw_reply).strip() if isinstance(raw_reply, str) else ""
            )
            seat_error = getattr(self.narrator_seat, "last_error", None)
            if not cleaned_reply:
                _, current_state = self.replay_state(session_id)
                error_msg = (
                    f"Could not complete reply: {seat_error}"
                    if seat_error
                    else "The model sent back an empty reply."
                )
                had_staged_write = any(
                    etype == "tool_call"
                    and epayload.get("name") in ("save_note", "remove_note")
                    for etype, epayload in pending_specs
                )
                return TurnOutcome(
                    verdict="model_error",
                    emission=error_msg,
                    viewport=None,
                    state=current_state,
                    receipts=(NOTHING_SAVED,) if had_staged_write else (),
                )
            emission = cleaned_reply
        else:
            emission = fallback

        # 7. Externalize user/reply/tool payloads into content-addressed raw_pile refs,
        #    then atomically commit raw rows + all staged events + turn_committed in one transaction.
        commit_payload: dict[str, Any] = {
            "emission": emission,
            "player_input": clean_input,
        }
        if clean_msg_id is not None:
            commit_payload["message_id"] = clean_msg_id
        seat_usage = (
            getattr(self.narrator_seat, "last_usage", None)
            if self.narrator_seat is not None
            else None
        )
        if seat_usage is not None:
            raw_tc = getattr(seat_usage, "tool_calls", ())
            tool_call_count = raw_tc if isinstance(raw_tc, int) else len(raw_tc)
            commit_payload["usage"] = {
                "model": str(getattr(seat_usage, "model", "")),
                "service_tier": str(getattr(seat_usage, "service_tier", "default")),
                "input_tokens": int(getattr(seat_usage, "input_tokens", 0)),
                "cached_tokens": int(getattr(seat_usage, "cached_tokens", 0)),
                "cache_write_tokens": int(getattr(seat_usage, "cache_write_tokens", 0)),
                "output_tokens": int(getattr(seat_usage, "output_tokens", 0)),
                "tool_calls": int(tool_call_count),
            }
        raw_events: list[tuple[str, Mapping[str, Any], Mapping[str, str] | None]] = [
            (etype, epayload, None) for etype, epayload in pending_specs
        ]
        raw_events.append(("turn_committed", commit_payload, vp.fingerprints))

        batch_events: list[tuple[str, Mapping[str, Any], Mapping[str, str] | None]] = []
        raw_items: dict[str, str] = {}
        for etype, epayload, fps in raw_events:
            ext_payload, item_raws = externalize_payload(etype, epayload)
            raw_items.update(item_raws)
            batch_events.append((etype, ext_payload, fps))

        self.ledger.append_batch(
            session_id,
            batch_events,
            chronos_ts=ts_iso,
            idempotency_key=clean_msg_id,
            raw_items=raw_items,
        )

        final_entries, final_state = self.replay_state(session_id)
        last_turn = None
        for last_turn in turns_with_lists(final_entries):
            pass
        committed_receipts = turn_receipts(*last_turn) if last_turn is not None else ()
        return TurnOutcome(
            verdict="commit",
            emission=emission,
            viewport=vp,
            state=final_state,
            receipts=committed_receipts,
        )
