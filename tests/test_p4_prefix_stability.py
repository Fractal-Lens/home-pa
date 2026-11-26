"""Deterministic tests for P4 hash-block placement and cross-turn prompt prefix stability.

Proves:
- No per-turn `<turn_hash>` sits inside P0-P3 or above `<recent_turns>` in P4.
- `<turn_hash>` renders strictly below `<recent_turns>` and immediately above `<player_input>`.
- `read_turn_hash` reads the stamp from its slot and `assemble_viewport` catches frozen mismatches.
- Across consecutive normal turns, P0-P3 stay 100% byte-identical AND every completed prior turn
  inside P4 remains an unchanged, byte-identical prefix of subsequent turns' P4 payloads.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from skein import (
    FROZEN_LAYERS,
    LayerBundle,
    SQLiteLedger,
    SkeinEngine,
    ViewportInvariantError,
    assemble_viewport,
    build_p0_kernel,
    build_p4,
    load_cartridge,
    make_element,
    parse_xml,
    read_turn_hash,
)


CARTRIDGE_PATH = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"
FIXED_UTC = datetime(2026, 11, 21, 17, 30, tzinfo=timezone.utc)


class _DeterministicNarrator:
    def narrate(self, viewport):  # type: ignore[no-untyped-def]
        p4_doc = parse_xml(viewport.moving_half)
        user_msg = p4_doc[-1].text or ""
        return f"Ack: {user_msg}"


def test_turn_hash_placement_and_integrity_checks() -> None:
    p0 = build_p0_kernel("narrator")
    p1 = make_element("p1", children=[make_element("note", text="rules")])
    p2 = make_element("p2", children=[make_element("user_base", attrib={"cartridge": "pa_v1"})])
    p3 = make_element("p3", children=[make_element("band", attrib={"id": "morning"})])

    # 1. Rejects <turn_hash> placed inside any frozen layer P0-P3.
    bad_p3 = make_element(
        "p3",
        children=[
            make_element("band", attrib={"id": "morning"}),
            make_element("turn_hash", attrib={"frozen": "bad"}),
        ],
    )
    ok_p4 = build_p4(fields={"turn": "1"}, verdict="reply", recent_turns=(), player_input="hi")
    with pytest.raises(ViewportInvariantError, match="P3"):
        assemble_viewport(LayerBundle(p0=p0, p1=p1, p2=p2, p3=bad_p3, p4=ok_p4))

    # 2. Rejects <turn_hash> placed at the top of P4 (above <recent_turns>).
    bad_top_p4 = make_element(
        "p4",
        children=[
            make_element("turn_hash", attrib={"ledger_head": "h1"}),
            make_element("recent_turns"),
            make_element("fields"),
            make_element("verdict", text="reply"),
            make_element("player_input", text="hi"),
        ],
    )
    with pytest.raises(ViewportInvariantError, match="immediately above <player_input>"):
        assemble_viewport(LayerBundle(p0=p0, p1=p1, p2=p2, p3=p3, p4=bad_top_p4))

    # 3. Rejects <turn_hash frozen="..."> if it disagrees with computed P0-P3 fingerprint.
    mismatched_p4 = build_p4(
        fields={"turn": "1"},
        verdict="reply",
        recent_turns=(),
        player_input="hi",
        turn_hash={"frozen": "sha256:c14n-v1:0000000000000000", "ledger_head": "sha256:genesis"},
    )
    with pytest.raises(ViewportInvariantError, match="mismatch"):
        assemble_viewport(LayerBundle(p0=p0, p1=p1, p2=p2, p3=p3, p4=mismatched_p4))


def test_consecutive_normal_turns_keep_p0_p3_and_prior_p4_history_prefix_byte_identical() -> None:
    ledger = SQLiteLedger(":memory:")
    engine = SkeinEngine(
        load_cartridge(CARTRIDGE_PATH),
        ledger,
        narrator_seat=_DeterministicNarrator(),
    )
    sid = "sess_prefix_stability_01234567"

    prompts = [
        "First message about coffee.",
        "Second message about rain.",
        "Third message about dinner.",
        "Fourth message about books.",
    ]
    outcomes = [engine.run_turn(sid, msg, now_utc=FIXED_UTC) for msg in prompts]
    ledger.close()

    # Every turn's frozen half (P0-P3) must be 100% byte-for-byte identical and contain no <turn_hash>.
    baseline_frozen = outcomes[0].viewport.frozen_half  # type: ignore[union-attr]
    baseline_frozen_fp = outcomes[0].viewport.frozen_fingerprint  # type: ignore[union-attr]

    seen_ledger_heads: list[str] = []
    for idx, out in enumerate(outcomes):
        vp = out.viewport
        assert vp is not None
        assert vp.frozen_half == baseline_frozen
        assert vp.frozen_fingerprint == baseline_frozen_fp
        for layer in FROZEN_LAYERS:
            assert b"turn_hash" not in vp.layers[layer]

        # Inspect exact P4 child ordering:
        # <recent_turns> first ... <turn_hash> strictly below <recent_turns> & immediately above <player_input>.
        p4_doc = parse_xml(vp.moving_half)
        tags = [child.tag for child in p4_doc]
        assert tags[0] == "recent_turns"
        assert tags[-2] == "turn_hash"
        assert tags[-1] == "player_input"
        assert tags.index("turn_hash") > tags.index("recent_turns")

        stamp = read_turn_hash(vp.moving_half)
        assert stamp is not None
        assert stamp["frozen"] == baseline_frozen_fp
        seen_ledger_heads.append(stamp["ledger_head"])

    # Sliding hash advances its ledger_head each turn while leaving history untouched.
    assert len(set(seen_ledger_heads)) == len(prompts)

    # Prefix-stability proof across consecutive turns inside P4:
    # For each turn k -> k+1, everything in P4 up through the last completed </turn>
    # of turn k's <recent_turns> is a byte-for-byte unchanged prefix of turn k+1's P4!
    for k in range(1, len(outcomes) - 1):
        prev_p4 = outcomes[k].viewport.moving_half  # type: ignore[union-attr]
        next_p4 = outcomes[k + 1].viewport.moving_half  # type: ignore[union-attr]

        close_tag = b"</recent_turns>"
        history_end = prev_p4.index(close_tag)
        completed_history_prefix = prev_p4[:history_end]
        assert completed_history_prefix.startswith(
            b'<p4><recent_turns><turn at="2026-11-21 09:30" role="user">'
        )
        assert next_p4.startswith(completed_history_prefix), (
            f"Turn {k + 2} P4 mutated completed prior history prefix from turn {k + 1}"
        )


def test_chunked_thirty_turn_window_drops_ten_turns_at_t31_and_t41() -> None:
    """Across default max_turns=30, evict_chunk=10 (small messages):
    - Every turn preserves P0-P3 byte-for-byte and exact P4 child ordering
      [recent_turns, fields, verdict, turn_hash, player_input].
    - From T=1 to T=30 completed turns, every prior turn stays byte-for-byte locked
      in the P4 prefix.
    - At T=31, the window drops 10 turns at once (down to 21 turns: Turn 11..31),
      then stays prefix-locked again from T=31 through T=40.
    - At T=41, the window drops another 10 turns (down to 21 turns: Turn 21..41).
    """
    ledger = SQLiteLedger(":memory:")
    engine = SkeinEngine(
        load_cartridge(CARTRIDGE_PATH),
        ledger,
        narrator_seat=_DeterministicNarrator(),
    )
    sid = "sess_window_30_chunk_10_012345"

    # Run 42 turns: outcomes[T] sees exactly T completed turns in <recent_turns> (T = 0..41).
    outcomes = [
        engine.run_turn(sid, f"Turn {i:02d} message", now_utc=FIXED_UTC)
        for i in range(1, 43)
    ]
    ledger.close()

    baseline_frozen = outcomes[0].viewport.frozen_half  # type: ignore[union-attr]
    baseline_frozen_fp = outcomes[0].viewport.frozen_fingerprint  # type: ignore[union-attr]

    for t_completed, out in enumerate(outcomes):
        vp = out.viewport
        assert vp is not None
        assert vp.frozen_half == baseline_frozen
        assert vp.frozen_fingerprint == baseline_frozen_fp

        p4_doc = parse_xml(vp.moving_half)
        assert [child.tag for child in p4_doc] == [
            "recent_turns",
            "fields",
            "verdict",
            "turn_hash",
            "player_input",
        ]

        if t_completed <= 30:
            expected_shown = t_completed
        elif t_completed <= 40:
            expected_shown = t_completed - 10
        else:
            expected_shown = t_completed - 20
        assert len(list(p4_doc[0])) == expected_shown * 2

    assert outcomes[0].viewport.moving_half.startswith(b"<p4><recent_turns></recent_turns><fields>")  # type: ignore[union-attr]

    close_tag = b"</recent_turns>"

    # T=1..30: P4 history prefix stays byte-identical on every turn.
    for t_prev in range(1, 30):
        prev_p4 = outcomes[t_prev].viewport.moving_half  # type: ignore[union-attr]
        next_p4 = outcomes[t_prev + 1].viewport.moving_half  # type: ignore[union-attr]
        prefix = prev_p4[: prev_p4.index(close_tag)]
        assert next_p4.startswith(prefix), f"Prefix broke between T={t_prev} and T={t_prev + 1}"

    # T=31: shifts cleanly (drops Turns 1..10 -> 21 turns: Turn 11..31).
    p4_t30 = outcomes[30].viewport.moving_half  # type: ignore[union-attr]
    p4_t31 = outcomes[31].viewport.moving_half  # type: ignore[union-attr]
    assert not p4_t31.startswith(p4_t30[: p4_t30.index(close_tag)])
    t31_turns = list(parse_xml(p4_t31)[0])
    assert len(t31_turns) == 42  # 21 turns * 2
    assert t31_turns[0].text == "Turn 11 message"
    assert t31_turns[-1].text == "Ack: Turn 31 message"

    # T=31..40: prefix stays locked across the next 10 turns!
    for t_prev in range(31, 40):
        prev_p4 = outcomes[t_prev].viewport.moving_half  # type: ignore[union-attr]
        next_p4 = outcomes[t_prev + 1].viewport.moving_half  # type: ignore[union-attr]
        prefix = prev_p4[: prev_p4.index(close_tag)]
        assert next_p4.startswith(prefix), f"Prefix broke between T={t_prev} and T={t_prev + 1}"

    # T=41: shifts again (drops Turns 11..20 -> 21 turns: Turn 21..41).
    p4_t40 = outcomes[40].viewport.moving_half  # type: ignore[union-attr]
    p4_t41 = outcomes[41].viewport.moving_half  # type: ignore[union-attr]
    assert not p4_t41.startswith(p4_t40[: p4_t40.index(close_tag)])
    t41_turns = list(parse_xml(p4_t41)[0])
    assert len(t41_turns) == 42  # 21 turns * 2
    assert t41_turns[0].text == "Turn 21 message"
    assert t41_turns[-1].text == "Ack: Turn 41 message"
    assert outcomes[41].viewport.frozen_half == baseline_frozen  # type: ignore[union-attr]
