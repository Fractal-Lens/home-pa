"""Extensible local tool registry for Skein (stdlib + required `tzdata` for world time)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
from typing import Any


ToolHandler = Callable[[Mapping[str, Any]], dict[str, Any]]
HttpGetFn = Callable[[str], dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    """Declarative specification and handler for one local Skein tool."""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def to_openai_schema(self) -> dict[str, Any]:
        """Return an OpenAI Responses API function-tool definition."""
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "strict": True,
        }


class ToolRegistry:
    """Extensible registry of local tools with deterministic schema ordering."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        name = spec.name.strip()
        if not name:
            raise ValueError("tool name must be non-empty")
        self._tools[name] = spec

    def list_tools(self) -> tuple[str, ...]:
        """Return registered tool names in deterministic sorted order."""
        return tuple(sorted(self._tools))

    def list_specs(self) -> tuple[ToolSpec, ...]:
        """Return registered ToolSpecs in deterministic name order."""
        return tuple(self._tools[name] for name in sorted(self._tools))

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def openai_schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI tool schemas in deterministic name order (prefix-cache safe)."""
        return [self._tools[name].to_openai_schema() for name in sorted(self._tools)]

    def execute(self, name: str, arguments: Mapping[str, Any] | str) -> dict[str, Any]:
        """Execute a registered tool safely and return a JSON-serializable dict."""
        spec = self._tools.get(name)
        if spec is None:
            return {"error": f"Unknown tool: {name}"}

        if isinstance(arguments, str):
            try:
                parsed = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError as exc:
                return {"error": f"Invalid JSON arguments for {name}: {exc}"}
        elif isinstance(arguments, Mapping):
            parsed = dict(arguments)
        else:
            return {"error": f"Unsupported arguments type for {name}"}

        if not isinstance(parsed, dict):
            return {"error": f"Tool arguments for {name} must be a JSON object"}

        try:
            result = spec.handler(parsed)
        except Exception as exc:
            return {"error": f"Tool {name} failed: {exc}"}

        if not isinstance(result, dict):
            return {"result": result}
        return result


def build_default_tool_registry(
    *,
    db_path: Path | str | None = None,
    default_timezone: str | None = None,
    timezone: str | None = None,
    session_id: str = "",
    http_get: HttpGetFn | None = None,
    now_fn: Callable[[], datetime] | None = None,
    search_fetch: Callable[[str], str] | None = None,
    tavily_fetch: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
    news_fetch: Callable[[str], str] | None = None,
    page_fetch: Callable[[str], tuple[str, str, str]] | None = None,
    tavily_extract: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
    tavily_api_key: str | None = None,
) -> ToolRegistry:
    """Create the default registry with free, keyless local & web tools."""
    from skein.tools.calendar_tool import make_calendar_tools
    from skein.tools.news import make_news_tool
    from skein.tools.notes import make_note_tools
    from skein.tools.time_tool import make_time_tool
    from skein.tools.weather import make_weather_tool
    from skein.tools.web_search import make_web_search_tool
    from skein.tools.webpage import make_webpage_tool

    effective_tz = default_timezone if default_timezone is not None else timezone
    _ = db_path, session_id

    registry = ToolRegistry()
    registry.register(make_weather_tool(http_get=http_get))
    registry.register(make_time_tool(now_fn=now_fn, default_timezone=effective_tz))
    registry.register(make_web_search_tool(http_fetch=search_fetch, tavily_fetch=tavily_fetch))
    registry.register(make_news_tool(http_fetch=news_fetch))
    registry.register(
        make_webpage_tool(
            http_fetch=page_fetch,
            tavily_extract=tavily_extract,
            tavily_api_key=tavily_api_key,
        )
    )
    for spec in make_note_tools():
        registry.register(spec)
    for spec in make_calendar_tools(now_fn=now_fn, default_timezone=effective_tz):
        registry.register(spec)
    return registry
