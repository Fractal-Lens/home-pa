"""P47d-P47g: a reply never shows a damaged or leftover wrapper tag (F55, F37).

The model sometimes damages the tag that wraps its reply ("<emissionHello</emission>")
or leaves half of it behind. Saved replies feed the next turn's history, so one bad
reply teaches the model to repeat it: both ends of that loop are checked here.
"""

from __future__ import annotations

import http.client
import json
from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any

import pytest

import app as web_app
from adapters.openai_seat import OpenAINarratorSeat
from skein import SQLiteLedger, SkeinEngine, load_cartridge

REPO_ROOT = Path(__file__).resolve().parent.parent
CARTRIDGE_PATH = REPO_ROOT / "cartridges" / "pa_v1" / "blueprint.xml"
FIXED_UTC = datetime(2026, 12, 23, 18, 52, tzinfo=timezone.utc)
CONTINUE_LINE = '(I stopped there — say "continue" for more.)'
SESSION = "sess_p47_stray_tags_0123456789"

DAMAGED = [
    # F55: the opening tag has lost its ">" (the PM's photo, 2026-12-23).
    (
        "<emissionTotally fair. We can keep it casual and concise.</emission>",
        "Totally fair. We can keep it casual and concise.",
    ),
    ("<emissionword</emission>", "word"),
    ("<emission\nLine one.\nLine two.\n</emission>", "Line one.\nLine two."),
    ("<EMISSIONHello.</EMISSION>", "Hello."),
    ("<emissionHello.", "Hello."),
    (
        "<emissionWrap it like <emission>hi</emission> and the rest matters.</emission>",
        "Wrap it like <emission>hi</emission> and the rest matters.",
    ),
    # The other end: a closing tag that is damaged, missing or on its own.
    ("<emission>Hello.</emission", "Hello."),
    ("<emission>Hello.", "Hello."),
    ("Hello.</emission>", "Hello."),
    # F37: a stray </em>.
    ("<emission>Hello there.</em></emission>", "Hello there."),
    ("<em>Hello there.</em></emission>", "Hello there."),
    ("Hello there. </em>", "Hello there."),
]

KEPT_WHOLE = [
    "Use <em>italics</em> in HTML.",
    "Wrap it in <em>this</em>",
    "The reply sits in an <emission> tag, and <emission is how it starts.",
    "<emissions> is not our tag.",
    "Global emission totals fell.",
    "3 < 5 and 7 > 2",
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OPENAI_MODEL",
        "OPENAI_SERVICE_TIER",
        "OPENAI_CACHE_MARKERS",
        "OPENAI_CACHE_TTL",
        "MAX_OUTPUT_TOKENS",
        "MODEL_VERBOSITY",
        "MODEL_TIMEOUT_S",
    ):
        monkeypatch.delenv(name, raising=False)


def _response(text: str, *, capped: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
        "usage": {"input_tokens": 300, "output_tokens": 20},
    }
    if capped:
        body["status"] = "incomplete"
        body["incomplete_details"] = {"reason": "max_output_tokens"}
    return body


def _seat(responses: list[dict[str, Any]], sent: list[dict[str, Any]], *, fallback: bool = True):
    def _transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        sent.append(payload)
        return responses[len(sent) - 1]

    return OpenAINarratorSeat(
        api_key="sk-test-fake",
        allow_untagged_fallback=fallback,
        max_retries=1,
        transport=_transport,
        sleep_fn=lambda _: None,
    )


def _one_turn(raw: str, *, capped: bool = False, fallback: bool = True):
    sent: list[dict[str, Any]] = []
    ledger = SQLiteLedger(":memory:")
    try:
        seat = _seat([_response(raw, capped=capped)], sent, fallback=fallback)
        engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, narrator_seat=seat)
        out = engine.run_turn(SESSION, "hello", now_utc=FIXED_UTC)
        entries, _ = engine.replay_state(SESSION)
        saved = [e.payload["emission"] for e in entries if e.event_type == "turn_committed"]
        return out, saved, len(sent)
    finally:
        ledger.close()


@pytest.mark.parametrize(("raw", "expected"), DAMAGED)
def test_p47d_damaged_tags_are_never_shown_or_saved(raw: str, expected: str) -> None:
    out, saved, calls = _one_turn(raw)
    assert out.verdict == "commit"
    assert out.emission == expected
    assert saved == [expected]
    assert calls == 1


def test_p47d_a_damaged_opening_tag_needs_no_second_paid_call() -> None:
    out, saved, calls = _one_turn("<emissionHello.</emission>", fallback=False)
    assert (out.verdict, saved, calls) == ("commit", ["Hello."], 1)


def test_p47d_damaged_tags_with_nothing_inside_save_nothing() -> None:
    out, saved, calls = _one_turn("<emission</emission>")
    assert (out.verdict, saved, calls) == ("model_error", [], 1)


@pytest.mark.parametrize(
    "raw",
    [
        "<emissionHere is the start",
        "<emissionHere is the start</emission>",
        "<emission>Here is the start</emission",
    ],
)
def test_p47e_a_cut_off_reply_with_a_damaged_tag_shows_only_its_text(raw: str) -> None:
    out, saved, calls = _one_turn(raw, capped=True)
    assert out.emission == f"Here is the start\n\n{CONTINUE_LINE}"
    assert saved == [out.emission]
    assert calls == 1


@pytest.mark.parametrize("raw", KEPT_WHOLE)
def test_p47f_ordinary_text_and_inline_tags_are_kept_whole(raw: str) -> None:
    out, saved, _ = _one_turn(raw)
    assert out.emission == raw
    assert saved == [raw]


def test_p47g_a_reply_saved_damaged_is_shown_and_sent_clean_and_stays_as_saved(
    tmp_path: Path,
) -> None:
    db = tmp_path / "p47g.sqlite3"
    damaged = "<emissionGot it, short and friendly.</emission>"
    ledger = SQLiteLedger(db)
    sent: list[dict[str, Any]] = []
    try:
        ledger.append(
            SESSION,
            "turn_committed",
            {"player_input": "keep it short", "emission": damaged, "message_id": "msg-p47g-1"},
            chronos_ts="2026-12-23T18:50:00Z",
        )
        engine = SkeinEngine(
            load_cartridge(CARTRIDGE_PATH),
            ledger,
            narrator_seat=_seat([_response("<emission>Sure.</emission>")], sent),
        )
        # The next turn's prompt holds the old reply without its tags.
        out = engine.run_turn(SESSION, "so lets see", now_utc=FIXED_UTC)
        assert out.emission == "Sure."
        history = json.dumps(sent[0]["input"][1:])
        assert "Got it, short and friendly." in history
        assert "emission" not in history

        # A resend of the old message returns the clean text, with no model call.
        again = engine.run_turn(
            SESSION, "keep it short", now_utc=FIXED_UTC, message_id="msg-p47g-1"
        )
        assert again.emission == "Got it, short and friendly."
        assert len(sent) == 1

        # The ledger is append-only: the saved record itself never changes.
        entries, _ = engine.replay_state(SESSION)
        saved = [e.payload["emission"] for e in entries if e.event_type == "turn_committed"]
        assert saved == [damaged, "Sure."]
    finally:
        ledger.close()

    # The page's reload shows it clean too.
    server = web_app.create_server(
        host="127.0.0.1",
        port=0,
        db_path=db,
        session_id=SESSION,
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=_seat([], []),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request("GET", "/api/history")
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 200
        replies = [m["text"] for m in body["messages"] if m["role"] == "assistant"]
        assert replies == ["Got it, short and friendly.", "Sure."]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
