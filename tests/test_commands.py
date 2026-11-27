"""Locked tests for skein.commands — local `skein:` command router and `skein: diagnostic`.

Verifies:
- Case-insensitive `skein:` prefix + optional whitespace + command matching (normalized to lowercase).
- Bare prefixes, prose with punctuation, or non-leading prefixes bypass commands and go to normal chat.
- Unknown `skein: <cmd>` returns a short local reply (`Unknown command. Try skein: commands`).
- `skein: diagnostic` never calls OpenAI, never mutates SQLite history, never alters P0-P3.
- Extensibility for future commands (e.g., `skein: clear cache`, `skein: collapse`).
- Identical behavior over `app.py`'s `/api/chat` endpoint.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import urllib.request

import pytest

from adapters.openai_seat import OpenAINarratorSeat
from app import create_server
from skein import (
    CommandContext,
    CommandRegistry,
    SQLiteLedger,
    SkeinEngine,
    ToolSpec,
    build_default_registry,
    build_default_tool_registry,
    load_cartridge,
    parse_command,
)


CARTRIDGE_PATH = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"
FIXED_UTC = datetime(2026, 11, 21, 17, 30, tzinfo=timezone.utc)


def test_parse_command_enforces_strict_lowercase_and_optional_whitespace() -> None:
    assert parse_command("skein: diagnostic") == "diagnostic"
    assert parse_command("skein:diagnostic") == "diagnostic"
    assert parse_command("  skein:   diagnostic  ") == "diagnostic"
    assert parse_command("skein: clear cache") == "clear cache"
    assert parse_command("skein:   clear   cache") == "clear cache"
    assert parse_command("skein:collapse") == "collapse"

    # Case-insensitive prefix and command names normalize to lowercase.
    assert parse_command("Skein: diagnostic") == "diagnostic"
    assert parse_command("SKEIN: diagnostic") == "diagnostic"
    assert parse_command("skein: Diagnostic") == "diagnostic"
    assert parse_command("skein: DIAGNOSTIC") == "diagnostic"
    assert parse_command("skein: clear Cache") == "clear cache"
    assert parse_command("Skein:help") == "help"

    # Bare prefix, prose with punctuation, or non-leading prefix -> normal chat (None).
    for normal_chat in (
        "skein:",
        "skein:   ",
        "skein: what is a skein?",
        "hello skein: diagnostic",
    ):
        assert parse_command(normal_chat) is None


def test_registry_extensibility_and_unknown_lowercase_command_error() -> None:
    reg = build_default_registry()
    reg.register("clear cache", lambda ctx: "cache cleared", description="Reset prompt cache key.")
    reg.register("collapse", lambda ctx: "collapsed", description="Compact old turns.")

    assert reg.list_commands() == ("clear cache", "collapse", "command", "diagnostic", "notes", "tools")

    with pytest.raises(ValueError, match="lowercase"):
        reg.register("Clear Cache", lambda ctx: "bad")

    ledger = SQLiteLedger(":memory:")
    engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger)
    ctx = CommandContext(engine=engine, session_id="sess_cmd_ext", now_utc=FIXED_UTC)

    res_clear = reg.dispatch("skein: clear cache", ctx)
    assert res_clear is not None and res_clear.ok and res_clear.output == "cache cleared"

    # `skein: command` and its alias `skein: commands` dynamically list newly registered commands!
    res_cmd = reg.dispatch("skein: command", ctx)
    res_cmds = reg.dispatch("skein:commands", ctx)
    assert res_cmd is not None and res_cmds is not None
    assert res_cmd.output == res_cmds.output
    assert "skein: clear cache" in res_cmd.output
    assert "skein: collapse" in res_cmd.output
    assert "skein: diagnostic" in res_cmd.output
    assert "skein: tools" in res_cmd.output
    assert "skein: commands" in res_cmd.output

    res_unknown = reg.dispatch("skein: bogus", ctx)
    assert res_unknown is not None
    assert res_unknown.ok is False
    assert res_unknown.output == "Unknown command. Try skein: commands"


def test_tools_and_command_listing_commands_are_dynamic_readonly_and_case_strict(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "cmd_tools.sqlite3"
    ledger = SQLiteLedger(db_path)
    tools = build_default_tool_registry(db_path=db_path)
    tools.register(
        ToolSpec(
            name="custom_ping",
            description="Return a local pong.",
            parameters={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            handler=lambda args: {"pong": True},
        )
    )
    engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, tool_registry=tools)
    reg = build_default_registry()

    t1 = engine.run_turn("sess_tools_cmd", "Hi!", now_utc=FIXED_UTC)
    assert t1.viewport is not None
    entries_before = ledger.read_all("sess_tools_cmd")
    frozen_before = t1.viewport.frozen_fingerprint

    ctx = CommandContext(engine=engine, session_id="sess_tools_cmd", now_utc=FIXED_UTC)

    # Both spaced and unspaced lowercase `skein: tools` list all registered tools dynamically.
    for raw in ("skein: tools", "skein:tools"):
        res = reg.dispatch(raw, ctx)
        assert res is not None and res.ok is True
        assert "get_weather" in res.output
        assert "get_current_time" in res.output
        assert "web_search" in res.output
        assert "read_webpage" in res.output
        assert "save_note" in res.output
        assert "get_notes" in res.output
        assert "remove_note" in res.output
        assert "get_month_calendar" in res.output
        assert "get_news" in res.output
        assert "date_info" in res.output
        assert "days_between" in res.output
        assert "offset_date" in res.output
        assert "custom_ping: Return a local pong." in res.output

    # Case-insensitive variants also dispatch locally without mutating history.
    for mixed_raw in ("Skein: tools", "skein: Tools", "Skein: command", "skein: Commands"):
        res_m = reg.dispatch(mixed_raw, ctx)
        assert res_m is not None and res_m.ok is True

    # Ledger and frozen prefix P0-P3 remain 100% untouched.
    assert ledger.read_all("sess_tools_cmd") == entries_before
    t2 = engine.run_turn("sess_tools_cmd", "Still here?", now_utc=FIXED_UTC)
    assert t2.viewport is not None
    assert t2.viewport.frozen_fingerprint == frozen_before
    ledger.close()


def test_diagnostic_command_does_not_call_openai_mutate_sqlite_or_change_p0_p3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_SERVICE_TIER", raising=False)
    api_calls = 0

    def fake_transport(url, headers, payload):  # type: ignore[no-untyped-def]
        nonlocal api_calls
        api_calls += 1
        return {
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "<emission>Hello!</emission>"}],
                }
            ],
            "usage": {
                "input_tokens": 900,
                "output_tokens": 22,
                "input_tokens_details": {"cached_tokens": 512},
            },
        }

    db_path = tmp_path / "diag.sqlite3"
    ledger = SQLiteLedger(db_path)
    seat = OpenAINarratorSeat(api_key="sk-test-fake", transport=fake_transport)
    engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, narrator_seat=seat)
    reg = build_default_registry()

    # Run turn 1 so we have committed history and real usage stats.
    t1 = engine.run_turn("sess_diag_1", "Hello PA", now_utc=FIXED_UTC)
    assert api_calls == 1
    assert t1.viewport is not None

    entries_before = ledger.read_all("sess_diag_1")
    head_before = ledger.head("sess_diag_1")
    frozen_before = t1.viewport.frozen_fingerprint

    # Run `skein: diagnostic` (both spaced and unspaced).
    for raw_cmd in ("skein: diagnostic", "skein:diagnostic"):
        result = reg.dispatch(
            raw_cmd,
            CommandContext(engine=engine, session_id="sess_diag_1", seat=seat, now_utc=FIXED_UTC),
        )
        assert result is not None
        assert result.ok is True
        text = result.output
        assert "gpt-6.1-terra" in text
        assert "service_tier=default" in text
        assert "low" in text
        assert "medium" in text
        assert "sess_diag_1" in text
        assert "1.9.0" in text
        assert "Turns: 1" in text
        assert frozen_before in text
        assert "P0" in text and "P1" in text and "P2" in text and "P3" in text and "P4" in text
        assert "900" in text and "512" in text and "22" in text

    # Zero extra OpenAI calls, zero SQLite ledger mutations.
    assert api_calls == 1
    assert ledger.read_all("sess_diag_1") == entries_before
    assert ledger.head("sess_diag_1") == head_before

    # Next real turn has byte-identical P0-P3 frozen prefix and no TripwireError.
    t2 = engine.run_turn("sess_diag_1", "Second turn", now_utc=FIXED_UTC)
    assert api_calls == 2
    assert t2.viewport is not None
    assert t2.viewport.frozen_fingerprint == frozen_before
    assert b"skein: diagnostic" not in t2.viewport.moving_half
    ledger.close()


def test_web_app_routes_local_commands_without_calling_model_or_saving_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_SERVICE_TIER", raising=False)
    api_calls = 0

    def fake_transport(url, headers, payload):  # type: ignore[no-untyped-def]
        nonlocal api_calls
        api_calls += 1
        return {
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "<emission>Normal reply.</emission>"}],
                }
            ],
            "usage": {"input_tokens": 400, "output_tokens": 12, "input_tokens_details": {"cached_tokens": 0}},
        }

    db_path = tmp_path / "web_cmd.sqlite3"
    seat = OpenAINarratorSeat(api_key="sk-test-fake", transport=fake_transport)
    server = create_server(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        session_id="sess_web_cmd",
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=seat,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def post_chat(msg: str) -> dict[str, object]:
        req = urllib.request.Request(
            f"{base}/api/chat",
            data=json.dumps({"message": msg}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_history() -> list[dict[str, str]]:
        with urllib.request.urlopen(f"{base}/api/history", timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))["messages"]

    try:
        # 1. `skein: diagnostic` runs locally, zero API calls, zero history entries.
        r_diag = post_chat("skein: diagnostic")
        assert "gpt-6.1-terra" in str(r_diag["reply"])
        assert "service_tier=default" in str(r_diag["reply"])
        assert api_calls == 0
        assert get_history() == []

        # 2. Unknown commands (any case) return short local reply, zero API calls, zero history.
        r_unk = post_chat("skein: nope")
        assert r_unk["reply"] == "Unknown command. Try skein: commands"
        r_unk_cap = post_chat("Skein:help")
        assert r_unk_cap["reply"] == "Unknown command. Try skein: commands"
        assert api_calls == 0
        assert get_history() == []

        # 3. Mixed-case `SKEIN: diagnostic` also dispatches locally with zero API calls.
        r_cap = post_chat("SKEIN: diagnostic")
        assert "gpt-6.1-terra" in str(r_cap["reply"])
        assert api_calls == 0
        assert get_history() == []

        # 4. Normal chat (non-leading prefix) calls OpenAI & saves!
        r_chat = post_chat("hello skein: diagnostic")
        assert r_chat["reply"] == "Normal reply."
        assert api_calls == 1
        hist = get_history()
        assert len(hist) == 2
        assert hist[0] == {"role": "user", "text": "hello skein: diagnostic"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
