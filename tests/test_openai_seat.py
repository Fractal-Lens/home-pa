"""Locked unit tests for adapters.openai_seat and adapters.env.

Runs 100% offline via injected mock HTTP transport; verifies:
- Default model (`gpt-6.1-terra`) and request parameters (`service_tier="default"`,
  `reasoning={"effort": "low"}` with no summary, `text={"verbosity": "medium"}`)
- Exact P0-P3 / P4 wire mapping, `store: false`, `prompt_cache_key`, `<emission>`
  extraction, bounded retries, and usage/cache telemetry
- Local `.env` loading and `.gitignore` protection
"""

from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any

import pytest

from adapters.env import load_dotenv
from adapters.openai_seat import DEFAULT_MODEL, OpenAINarratorSeat, extract_emission
from skein import SQLiteLedger, SkeinEngine, load_cartridge


REPO_ROOT = Path(__file__).resolve().parent.parent
CARTRIDGE_PATH = REPO_ROOT / "cartridges" / "pa_v1" / "blueprint.xml"
FIXED_UTC = datetime(2026, 11, 21, 17, 30, tzinfo=timezone.utc)


def test_missing_api_key_raises_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAINarratorSeat()


def test_extract_emission_pulls_inner_text_and_rejects_untagged() -> None:
    assert extract_emission("scratch\n<emission>Hello PM!</emission>\ntrailing") == "Hello PM!"
    assert extract_emission("No tags here.") is None
    assert extract_emission("<emission>   </emission>") is None


def test_extract_emission_unwraps_em_shorthand_without_retrying() -> None:
    assert (
        extract_emission("<em>NYC is overcast right now, around 58°F.</em>")
        == "NYC is overcast right now, around 58°F."
    )
    assert extract_emission("<emission><em>Nested em text.</em></emission>") == "Nested em text."
    assert extract_emission("<emission>Mismatched close tag.</em>") == "Mismatched close tag."
    assert extract_emission("<em>   </em>") is None
    # Inline <em> inside regular prose is not mistaken for a whole-reply wrapper.
    assert extract_emission("Use <em>italics</em> in HTML.") is None

    calls = 0

    def em_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "<em>NYC is overcast right now.</em>"}],
                }
            ],
            "usage": {"input_tokens": 200, "output_tokens": 12, "input_tokens_details": {"cached_tokens": 0}},
        }

    seat = OpenAINarratorSeat(
        api_key="sk-test-fake",
        max_retries=1,
        allow_untagged_fallback=True,
        transport=em_transport,
        sleep_fn=lambda _: None,
    )
    ledger = SQLiteLedger(":memory:")
    engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, narrator_seat=seat)
    out = engine.run_turn("sess_em_fix_01234567890", "Weather in NYC?", now_utc=FIXED_UTC)
    ledger.close()

    assert out.verdict == "commit"
    assert out.emission == "NYC is overcast right now."
    assert "<em>" not in out.emission and "</em>" not in out.emission
    assert calls == 1  # Never retried / never billed twice.


def test_openai_seat_defaults_to_gpt61_terra_and_sends_configured_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_SERVICE_TIER", raising=False)
    monkeypatch.delenv("OPENAI_CACHE_MARKERS", raising=False)
    monkeypatch.delenv("OPENAI_CACHE_TTL", raising=False)
    captured_requests: list[dict[str, Any]] = []

    def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        captured_requests.append({"url": url, "headers": headers, "payload": payload})
        return {
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "<emission>Good morning! Ready whenever you are.</emission>",
                        }
                    ],
                }
            ],
            "usage": {
                "input_tokens": 1280,
                "output_tokens": 14,
                "input_tokens_details": {"cached_tokens": 1024},
            },
        }

    seat = OpenAINarratorSeat(
        api_key="sk-test-fake",
        transport=fake_transport,
    )
    ledger = SQLiteLedger(":memory:")
    engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, narrator_seat=seat)

    out = engine.run_turn("sess_live_pa_01", "Morning!", now_utc=FIXED_UTC)

    assert DEFAULT_MODEL == "gpt-6.1-terra"
    assert out.verdict == "commit"
    assert out.emission == "Good morning! Ready whenever you are."
    assert len(captured_requests) == 1

    req = captured_requests[0]
    assert req["url"].endswith("/responses")
    assert req["headers"]["Authorization"] == "Bearer sk-test-fake"

    body = req["payload"]
    assert body["model"] == "gpt-6.1-terra"
    assert body["service_tier"] == "default"
    assert body["reasoning"] == {"effort": "low"}
    assert "summary" not in body["reasoning"]
    assert body["text"] == {"verbosity": "medium"}
    assert body["store"] is False
    assert out.viewport is not None
    assert "instructions" not in body
    assert body["prompt_cache_options"] == {"mode": "explicit", "ttl": "30m"}
    assert body["input"] == [
        {
            "role": "developer",
            "content": [
                {
                    "type": "input_text",
                    "text": out.viewport.frozen_half.decode("utf-8"),
                    "prompt_cache_breakpoint": {"mode": "explicit"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "input_text",
                    "text": out.viewport.moving_half.decode("utf-8"),
                }
            ],
        },
    ]
    assert body["prompt_cache_key"].startswith("skein:narrator:")
    assert "sess_live_pa_01" not in body["prompt_cache_key"]
    assert "sess_live_pa_01" not in body["input"][0]["content"][0]["text"]

    assert seat.last_usage is not None
    assert seat.last_usage.model == "gpt-6.1-terra"
    assert seat.last_usage.input_tokens == 1280
    assert seat.last_usage.cached_tokens == 1024
    assert seat.last_usage.output_tokens == 14
    assert seat.last_usage.emission_tagged is True


def test_openai_seat_retries_once_on_missing_emission_then_falls_back_cleanly() -> None:
    attempts = 0

    def flaky_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal attempts
        attempts += 1
        text = "Forgot tags" if attempts == 1 else "<emission>Recovered on retry.</emission>"
        return {
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 200, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 0}},
        }

    seat = OpenAINarratorSeat(
        api_key="sk-test-fake",
        max_retries=1,
        transport=flaky_transport,
    )
    ledger = SQLiteLedger(":memory:")
    engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, narrator_seat=seat)

    out = engine.run_turn("sess_retry_01", "Hello?", now_utc=FIXED_UTC)
    assert attempts == 2
    assert out.emission == "Recovered on retry."

    def failing_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        raise OSError("network unreachable")

    failing_seat = OpenAINarratorSeat(
        api_key="sk-test-fake",
        max_retries=1,
        transport=failing_transport,
    )
    engine2 = SkeinEngine(load_cartridge(CARTRIDGE_PATH), ledger, narrator_seat=failing_seat)
    out2 = engine2.run_turn("sess_fail_01", "Hello?", now_utc=FIXED_UTC)
    assert out2.verdict == "model_error"
    assert "network unreachable" in out2.emission.lower()
    assert [e for e in ledger.read_all("sess_fail_01") if e.event_type == "turn_committed"] == []


def test_empty_and_untagged_http_200_replies_set_last_error_and_never_commit() -> None:
    def empty_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "output": [{"type": "message", "role": "assistant", "content": []}],
            "usage": {"input_tokens": 120, "output_tokens": 0, "input_tokens_details": {"cached_tokens": 0}},
        }

    def untagged_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Plain text without tags."}],
                }
            ],
            "usage": {"input_tokens": 120, "output_tokens": 8, "input_tokens_details": {"cached_tokens": 0}},
        }

    ledger = SQLiteLedger(":memory:")
    cartridge = load_cartridge(CARTRIDGE_PATH)
    try:
        for label, transport_fn in (("empty", empty_transport), ("untagged", untagged_transport)):
            sid = f"sess_live_guard_{label}"
            seat = OpenAINarratorSeat(
                api_key="sk-test-fake",
                max_retries=1,
                allow_untagged_fallback=False,
                transport=transport_fn,
                sleep_fn=lambda _: None,
            )
            engine = SkeinEngine(cartridge, ledger, narrator_seat=seat)
            out = engine.run_turn(sid, "Hello?", now_utc=FIXED_UTC)
            assert seat.last_error == "Model returned an empty or untagged reply."
            assert out.verdict == "model_error"
            assert "Model returned an empty or untagged reply." in out.emission
            assert "no live model seat" not in out.emission.lower()
            assert ledger.read_all(sid) == []
    finally:
        ledger.close()


def test_load_dotenv_reads_key_preserves_existing_env_and_gitignore_protects_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# Local secrets\nOPENAI_API_KEY="sk-from-dotenv"\nexport OPENAI_MODEL=gpt-6.1-terra\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", "custom-override")

    loaded = load_dotenv(env_file)
    assert loaded["OPENAI_API_KEY"] == "sk-from-dotenv"
    assert os.environ["OPENAI_API_KEY"] == "sk-from-dotenv"
    # Existing env var is preserved unless override=True.
    assert os.environ["OPENAI_MODEL"] == "custom-override"

    gitignore_lines = [
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    ]
    assert ".env" in gitignore_lines
