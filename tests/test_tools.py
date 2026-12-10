"""Locked unit tests for skein.tools and the stateless OpenAI tool execution loop.

Covers:
- ToolRegistry extensibility, deterministic OpenAI schema ordering, and safe error wrapping.
- `get_weather` with mocked Open-Meteo geocoding + forecast HTTP responses (Fahrenheit default).
- `get_current_time` for local, UTC, world IANA timezones, fixed offsets, and 12-hour formatting.
- Full stateless (`store: false`) OpenAI tool loop verifying P0-P3 frozen prefix stability
  across tool rounds and subsequent turns.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from adapters.openai_seat import OpenAINarratorSeat
from skein import (
    SQLiteLedger,
    SkeinEngine,
    ToolRegistry,
    ToolSpec,
    build_default_tool_registry,
    date_info,
    days_between,
    get_current_time,
    get_month_calendar,
    get_news,
    get_weather,
    load_cartridge,
    offset_date,
)
from skein.tools import InMemoryNotesStore


CARTRIDGE_PATH = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"
FIXED_UTC = datetime(2026, 11, 21, 17, 30, tzinfo=timezone.utc)  # 9:30 AM PST / 12:30 PM EST / 2:30 AM JST (+1d)


def _mock_open_meteo(url: str) -> dict[str, Any]:
    if "geocoding-api.open-meteo.com" in url:
        if "Nowhereville" in url:
            return {}
        if "Portland%2C+Oregon" in url:
            # Simulate comma-formatted miss so fallback city search is exercised.
            return {}
        if "Portland" in url:
            return {
                "results": [
                    {
                        "name": "Portland",
                        "admin1": "Maine",
                        "country": "United States",
                        "country_code": "US",
                        "latitude": 43.66,
                        "longitude": -70.25,
                        "timezone": "America/New_York",
                    },
                    {
                        "name": "Portland",
                        "admin1": "Oregon",
                        "country": "United States",
                        "country_code": "US",
                        "latitude": 45.5231,
                        "longitude": -122.6765,
                        "timezone": "America/Los_Angeles",
                    },
                ]
            }
        return {
            "results": [
                {
                    "name": "Seattle",
                    "admin1": "Washington",
                    "country": "United States",
                    "country_code": "US",
                    "latitude": 47.6062,
                    "longitude": -122.3321,
                    "timezone": "America/Los_Angeles",
                }
            ]
        }

    assert "api.open-meteo.com/v1/forecast" in url
    assert "temperature_unit=fahrenheit" in url
    return {
        "timezone": "America/Los_Angeles",
        "current": {
            "temperature_2m": 54.2,
            "apparent_temperature": 51.8,
            "relative_humidity_2m": 78,
            "weather_code": 61,
            "wind_speed_10m": 7.5,
        },
        "daily": {
            "time": ["2026-11-21", "2026-11-22"],
            "temperature_2m_max": [57.0, 55.0],
            "temperature_2m_min": [44.0, 42.0],
            "precipitation_probability_max": [80, 40],
            "weather_code": [61, 2],
        },
    }


def test_get_weather_uses_open_meteo_fahrenheit_and_handles_comma_fallback() -> None:
    res = get_weather("Seattle", http_get=_mock_open_meteo)
    assert res["location"] == "Seattle, Washington, United States"
    assert res["units"]["temperature"] == "F"
    assert res["current"]["temperature_f"] == 54.2
    assert res["current"]["condition"] == "Light rain"
    assert res["forecast_days"][0]["high_f"] == 57.0

    # Comma-formatted "Portland, Oregon" resolves Oregon over Maine via retry fallback.
    res_pdx = get_weather("Portland, Oregon", http_get=_mock_open_meteo)
    assert res_pdx["location"] == "Portland, Oregon, United States"

    missing = get_weather("Nowhereville", http_get=_mock_open_meteo)
    assert "error" in missing


def test_get_current_time_formats_12h_for_local_world_and_offsets() -> None:
    fixed = lambda: FIXED_UTC

    local_res = get_current_time("local", now_fn=fixed)
    assert "error" not in local_res
    assert local_res["time_12h"].endswith(("AM", "PM"))

    ny = get_current_time("America/New_York", now_fn=fixed)
    assert ny["time_12h"] == "12:30 PM"
    assert ny["date"] == "Saturday, November 21, 2026"

    tokyo = get_current_time("Asia/Tokyo", now_fn=fixed)
    assert tokyo["time_12h"] == "2:30 AM"
    assert tokyo["date"] == "Sunday, November 22, 2026"

    offset_res = get_current_time("-08:00", now_fn=fixed)
    assert offset_res["time_12h"] == "9:30 AM"

    bad = get_current_time("Mars/Olympus_Mons", now_fn=fixed)
    assert "error" in bad


def test_tool_registry_is_extensible_and_handles_errors_safely(tmp_path: Path) -> None:
    db_path = tmp_path / "reg.sqlite3"
    reg = build_default_tool_registry(db_path=db_path, http_get=_mock_open_meteo, now_fn=lambda: FIXED_UTC)
    expected_default = (
        "date_info",
        "days_between",
        "get_current_time",
        "get_month_calendar",
        "get_news",
        "get_notes",
        "get_weather",
        "offset_date",
        "remove_note",
        "save_note",
    )
    assert reg.list_tools() == expected_default

    reg.register(
        ToolSpec(
            name="coin_flip",
            description="Flip a deterministic coin.",
            parameters={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            handler=lambda args: {"side": "heads"},
        )
    )
    expected_with_coin = tuple(sorted((*expected_default, "coin_flip")))
    assert reg.list_tools() == expected_with_coin
    assert [s["name"] for s in reg.openai_schemas()] == list(expected_with_coin)

    assert reg.execute("coin_flip", "{}") == {"side": "heads"}
    assert "error" in reg.execute("unknown_tool", "{}")
    assert "error" in reg.execute("get_weather", "{not-json")


def test_in_memory_notes_overlay_and_outside_turn_guard(tmp_path: Path) -> None:
    store = InMemoryNotesStore()

    r1 = store.save_note("Groceries", "Oat milk")
    assert r1["saved"] is True
    assert r1["items"] == ["Oat milk"]

    # Case-insensitive & whitespace-collapsed duplicate is detected cleanly.
    r_dup = store.save_note("groceries", "  OAT   MILK ")
    assert r_dup["saved"] is False
    assert r_dup["already_exists"] is True
    assert r_dup["count"] == 1

    store.save_note("groceries", "Sourdough bread")
    store.save_note("Reading", "Skein 2.1 White Paper")

    single = store.get_notes("groceries")
    assert single["list_name"] == "Groceries"
    assert single["items"] == ["Oat milk", "Sourdough bread"]

    all_lists = store.get_notes(None)
    assert all_lists["list_count"] == 2
    assert all_lists["total_items"] == 3
    assert all_lists["lists"]["Reading"] == ["Skein 2.1 White Paper"]

    rem = store.remove_note("groceries", "oat milk")
    assert rem["removed"] is True
    assert rem["remaining_items"] == ["Sourdough bread"]

    rem_missing = store.remove_note("groceries", "nonexistent")
    assert rem_missing["removed"] is False

    # Calling note tool handlers directly outside a SkeinEngine turn returns a clean error dict.
    reg = build_default_tool_registry(db_path=tmp_path / "outside_turn.sqlite3", now_fn=lambda: FIXED_UTC)
    assert reg.execute("save_note", {"list_name": "groceries", "item": "x"}) == {
        "error": "Note tools only run inside a turn."
    }
    assert reg.execute("get_notes", {"list_name": None}) == {
        "error": "Note tools only run inside a turn."
    }
    assert reg.execute("remove_note", {"list_name": "groceries", "item": "x"}) == {
        "error": "Note tools only run inside a turn."
    }


def test_ledger_notes_are_isolated_per_session_via_replay(tmp_path: Path) -> None:
    db_path = tmp_path / "notes_sessions.sqlite3"
    ledger = SQLiteLedger(db_path)
    tools = build_default_tool_registry(db_path=db_path, now_fn=lambda: FIXED_UTC)
    cartridge = load_cartridge(CARTRIDGE_PATH)

    def _make_transport(item_name: str):
        step = {"n": 0}

        def _transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
            step["n"] += 1
            if step["n"] == 1:
                return {
                    "output": [
                        {
                            "type": "function_call",
                            "call_id": f"c_{item_name}",
                            "name": "save_note",
                            "arguments": json.dumps({"list_name": "groceries", "item": item_name}),
                        }
                    ],
                    "usage": {"input_tokens": 120, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 0}},
                }
            return {
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": f"<emission>Saved {item_name}.</emission>"}],
                    }
                ],
                "usage": {"input_tokens": 130, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 0}},
            }

        return _transport

    try:
        eng_a = SkeinEngine(
            cartridge,
            ledger,
            narrator_seat=OpenAINarratorSeat(api_key="sk-test-fake", tool_registry=tools, transport=_make_transport("Apples")),
            tool_registry=tools,
        )
        eng_b = SkeinEngine(
            cartridge,
            ledger,
            narrator_seat=OpenAINarratorSeat(api_key="sk-test-fake", tool_registry=tools, transport=_make_transport("Bananas")),
            tool_registry=tools,
        )
        eng_a.run_turn("sess_alpha_01234567890", "Save Apples", now_utc=FIXED_UTC)
        eng_b.run_turn("sess_beta_012345678901", "Save Bananas", now_utc=FIXED_UTC)

        _, state_a = eng_a.replay_state("sess_alpha_01234567890")
        _, state_b = eng_b.replay_state("sess_beta_012345678901")
        assert state_a.notes == {"groceries": ("Apples",)}
        assert state_b.notes == {"groceries": ("Bananas",)}
    finally:
        ledger.close()


def test_midnight_utc_boundary_respects_default_timezone_over_server_clock(tmp_path: Path) -> None:
    # 2026-11-22 03:00 UTC is still 7:00 PM on Saturday, November 21, 2026 in America/Los_Angeles.
    midnight_utc = datetime(2026, 11, 22, 3, 0, tzinfo=timezone.utc)
    fixed = lambda: midnight_utc

    t_local = get_current_time("local", now_fn=fixed, default_timezone="America/Los_Angeles")
    assert t_local["time_12h"] == "7:00 PM"
    assert t_local["date"] == "Saturday, November 21, 2026"

    today_la = date_info("today", now_fn=fixed, default_timezone="America/Los_Angeles")
    assert today_la["date"] == "2026-11-21"
    assert today_la["weekday"] == "Saturday"

    reg = build_default_tool_registry(
        db_path=tmp_path / "tz_reg.sqlite3",
        default_timezone="America/Los_Angeles",
        now_fn=fixed,
    )
    assert reg.execute("get_current_time", {"timezone": "local"})["time_12h"] == "7:00 PM"
    assert reg.execute("date_info", {"date_str": "today"})["date"] == "2026-11-21"


def test_calendar_lookup_and_date_math_tools_are_exact_and_readonly() -> None:
    fixed = lambda: FIXED_UTC  # 2026-11-21 (Saturday)

    cal = get_month_calendar(2026, 11)
    assert cal["month_name"] == "November"
    assert cal["days_in_month"] == 30
    assert cal["first_weekday"] == "Sunday"
    assert cal["is_leap_year"] is False
    assert "November 2026" in cal["calendar_text"]

    assert get_month_calendar(2024, 2)["days_in_month"] == 29
    assert "error" in get_month_calendar(2026, 13)

    info_today = date_info("today", now_fn=fixed)
    assert info_today["date"] == "2026-11-21"
    assert info_today["weekday"] == "Saturday"
    assert info_today["is_weekend"] is True

    xmas = date_info("2026-12-25", now_fn=fixed)
    assert xmas["weekday"] == "Friday"
    assert xmas["is_weekend"] is False
    assert "error" in date_info("not-a-date", now_fn=fixed)

    span = days_between("today", "2026-12-25", now_fn=fixed)
    assert span["days"] == 34
    assert span["weeks"] == 4
    assert span["remaining_days"] == 6
    assert span["direction"] == "future"

    past_span = days_between("2026-11-21", "2026-11-11", now_fn=fixed)
    assert past_span["days"] == -10
    assert past_span["direction"] == "past"

    two_weeks = offset_date("today", 14, now_fn=fixed)
    assert two_weeks["result_date"] == "2026-12-05"
    assert two_weeks["weekday"] == "Saturday"

    three_days_ago = offset_date("2026-11-21", -3, now_fn=fixed)
    assert three_days_ago["result_date"] == "2026-11-18"
    assert three_days_ago["weekday"] == "Wednesday"


def test_get_news_google_rss_top_headlines_search_suffix_strip_and_errors(tmp_path: Path) -> None:
    sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Top stories - Google News</title>
        <item>
          <title>Pacific Northwest Storm Brings High Winds - Seattle Times</title>
          <link>https://news.google.com/rss/articles/item1</link>
          <pubDate>Mon, 23 Nov 2026 12:00:00 GMT</pubDate>
          <source url="https://www.seattletimes.com">Seattle Times</source>
        </item>
        <item>
          <title>Clean Energy Record Set Overnight - Reuters</title>
          <link>https://news.google.com/rss/articles/item2</link>
          <pubDate>Mon, 23 Nov 2026 11:30:00 GMT</pubDate>
          <source url="https://www.reuters.com">Reuters</source>
        </item>
        <item>
          <title>Third Story Kept Out By Limit - AP News</title>
          <link>https://news.google.com/rss/articles/item3</link>
          <pubDate>Mon, 23 Nov 2026 10:00:00 GMT</pubDate>
          <source url="https://apnews.com">AP News</source>
        </item>
      </channel>
    </rss>"""

    fetched_urls: list[str] = []

    def _mock_rss(url: str) -> str:
        fetched_urls.append(url)
        return sample_rss

    # 1. Top headlines (topic=None) + max_results cap + duplicate ' - Publisher' stripping.
    top = get_news(None, max_results=2, http_fetch=_mock_rss)
    assert fetched_urls[-1] == "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"
    assert top["provider"] == "google_news_rss"
    assert top["topic"] == "top_headlines"
    assert top["result_count"] == 2
    assert top["articles"] == [
        {
            "title": "Pacific Northwest Storm Brings High Winds",
            "source": "Seattle Times",
            "published": "Mon, 23 Nov 2026 12:00:00 GMT",
            "url": "https://news.google.com/rss/articles/item1",
        },
        {
            "title": "Clean Energy Record Set Overnight",
            "source": "Reuters",
            "published": "Mon, 23 Nov 2026 11:30:00 GMT",
            "url": "https://news.google.com/rss/articles/item2",
        },
    ]

    # 2. Keyword search builds the Google News RSS search URL cleanly.
    topic_res = get_news("Seattle ferries", max_results=5, http_fetch=_mock_rss)
    assert fetched_urls[-1].startswith("https://news.google.com/rss/search?")
    assert "q=Seattle+ferries" in fetched_urls[-1]
    assert "hl=en-US" in fetched_urls[-1]
    assert topic_res["topic"] == "Seattle ferries"
    assert topic_res["result_count"] == 3

    # 3. Malformed XML and network errors return clean error dicts.
    bad_xml = get_news("broken", http_fetch=lambda _u: "<rss><unclosed></rss>")
    assert "error" in bad_xml and "malformed" in bad_xml["error"].lower()

    net_err = get_news("offline", http_fetch=lambda _u: (_ for _ in ()).throw(OSError("network down")))
    assert "error" in net_err and "network down" in net_err["error"]

    # 4. Registry integration + OpenAI strict schema verification.
    reg = build_default_tool_registry(db_path=tmp_path / "news_reg.sqlite3", news_fetch=_mock_rss)
    news_spec = reg.get("get_news")
    assert news_spec is not None
    schema = news_spec.to_openai_schema()
    assert schema["strict"] is True
    assert schema["parameters"]["additionalProperties"] is False
    assert set(schema["parameters"]["required"]) == {"topic", "max_results"}
    via_reg = reg.execute("get_news", {"topic": None, "max_results": 1})
    assert via_reg["result_count"] == 1
    assert via_reg["articles"][0]["source"] == "Seattle Times"


def test_openai_stateless_tool_loop_keeps_p0_p3_frozen_across_tool_and_followup_turns() -> None:
    captured_payloads: list[dict[str, Any]] = []

    def fake_openai_transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        captured_payloads.append(payload)
        call_num = len(captured_payloads)

        if call_num == 1:
            # Round 1: model emits encrypted reasoning + parallel tool calls for weather and time.
            return {
                "output": [
                    {
                        "id": "rs_001",
                        "type": "reasoning",
                        "encrypted_content": "enc_blob_abc123",
                        "summary": [],
                    },
                    {
                        "id": "fc_001",
                        "type": "function_call",
                        "call_id": "call_weather_1",
                        "name": "get_weather",
                        "arguments": json.dumps({"location": "Seattle"}),
                    },
                    {
                        "id": "fc_002",
                        "type": "function_call",
                        "call_id": "call_time_1",
                        "name": "get_current_time",
                        "arguments": json.dumps({"timezone": "Asia/Tokyo"}),
                    },
                ],
                "usage": {
                    "input_tokens": 1100,
                    "output_tokens": 35,
                    "input_tokens_details": {"cached_tokens": 900},
                },
            }

        if call_num == 2:
            # Round 2: model reads tool outputs and produces final <emission>.
            return {
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "<emission>It's 54°F with light rain in Seattle, and 2:30 AM in Tokyo.</emission>",
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 1350,
                    "output_tokens": 24,
                    "input_tokens_details": {"cached_tokens": 1100},
                },
            }

        # Turn 2 (normal non-tool turn)
        return {
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "<emission>Good call—definitely grab an umbrella!</emission>",
                        }
                    ],
                }
            ],
            "usage": {
                "input_tokens": 1200,
                "output_tokens": 14,
                "input_tokens_details": {"cached_tokens": 1050},
            },
        }

    tools = build_default_tool_registry(http_get=_mock_open_meteo, now_fn=lambda: FIXED_UTC)
    seat = OpenAINarratorSeat(
        api_key="sk-test-fake",
        tool_registry=tools,
        transport=fake_openai_transport,
    )
    ledger = SQLiteLedger(":memory:")
    cartridge = load_cartridge(CARTRIDGE_PATH)
    engine = SkeinEngine(cartridge, ledger, narrator_seat=seat, tool_registry=tools)

    # Turn 1 triggers two tool calls inside one turn.
    t1 = engine.run_turn("sess_tools_01", "What's Seattle weather and Tokyo time?", now_utc=FIXED_UTC)
    assert t1.verdict == "commit"
    assert "54°F" in t1.emission and "2:30 AM" in t1.emission
    assert len(captured_payloads) == 2

    round1, round2 = captured_payloads[0], captured_payloads[1]
    assert round1["store"] is False and round2["store"] is False
    # P0-P3 frozen developer message, tool schemas, and cache key stay 100% identical across tool rounds!
    assert "instructions" not in round1 and "instructions" not in round2
    assert round1["input"][0] == round2["input"][0]
    assert round1["tools"] == round2["tools"]
    assert round1["prompt_cache_key"] == round2["prompt_cache_key"]
    assert round1["include"] == ["reasoning.encrypted_content"]
    assert "summary" not in round1["reasoning"]
    assert "<capabilities>" in round1["input"][0]["content"][0]["text"]

    # Round 2 input contains original user msg + replayed reasoning & function calls + 2 tool outputs.
    r2_types = [item.get("type") for item in round2["input"] if "type" in item]
    assert r2_types == [
        "reasoning",
        "function_call",
        "function_call",
        "function_call_output",
        "function_call_output",
    ]
    tool_out_weather = json.loads(round2["input"][-2]["output"])
    tool_out_time = json.loads(round2["input"][-1]["output"])
    assert tool_out_weather["current"]["temperature_f"] == 54.2
    assert tool_out_time["time_12h"] == "2:30 AM"

    assert seat.last_usage is not None
    assert seat.last_usage.tool_calls == ("get_weather", "get_current_time")
    assert seat.last_usage.input_tokens == 2450
    assert seat.last_usage.cached_tokens == 2000

    # Turn 2 keeps P0-P3 byte-identical to Turn 1 (zero drift from tool execution!).
    t2 = engine.run_turn("sess_tools_01", "Sounds like umbrella weather.", now_utc=FIXED_UTC)
    assert t1.viewport is not None and t2.viewport is not None
    assert t1.viewport.frozen_half == t2.viewport.frozen_half
    assert t1.viewport.frozen_fingerprint == t2.viewport.frozen_fingerprint
    assert captured_payloads[2]["input"][0] == round1["input"][0]
    ledger.close()
