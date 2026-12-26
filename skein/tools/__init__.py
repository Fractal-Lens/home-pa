"""What the assistant can do: lists, weather, headlines, time and dates.

The model asks for a tool, and the harness runs it here. Weather comes from Open-Meteo
and headlines from Google News RSS. The rest runs locally.
"""

from skein.tools.calendar_tool import (
    date_info,
    days_between,
    get_month_calendar,
    make_calendar_tools,
    offset_date,
)
from skein.tools.news import get_news, make_news_tool
from skein.tools.notes import (
    InMemoryNotesStore,
    apply_note_entry,
    make_note_tools,
    normalize_note_text,
    note_key,
    replay_notes_entries,
)
from skein.tools.registry import (
    HttpGetFn,
    ToolHandler,
    ToolRegistry,
    ToolSpec,
    build_default_tool_registry,
)
from skein.tools.time_tool import get_current_time, make_time_tool
from skein.tools.weather import get_weather, make_weather_tool

__all__ = [
    "HttpGetFn",
    "InMemoryNotesStore",
    "ToolHandler",
    "ToolRegistry",
    "ToolSpec",
    "apply_note_entry",
    "build_default_tool_registry",
    "date_info",
    "days_between",
    "get_current_time",
    "get_month_calendar",
    "get_news",
    "get_weather",
    "make_calendar_tools",
    "make_news_tool",
    "make_note_tools",
    "make_time_tool",
    "make_weather_tool",
    "normalize_note_text",
    "note_key",
    "offset_date",
    "replay_notes_entries",
]
