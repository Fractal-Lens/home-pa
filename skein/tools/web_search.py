"""Web search tool with Tavily Search API primary provider and DuckDuckGo fallback.

Uses pure Python stdlib (`urllib.request`, `json`, `html.parser`) with zero
required third-party dependencies:
- Primary: Tavily Search API (`POST https://api.tavily.com/search`) when
  `TAVILY_API_KEY` is configured in the environment (or `tavily_fetch` is injected).
- Fallback: DuckDuckGo (optional `ddgs` package if installed, otherwise stdlib
  DuckDuckGo HTML endpoint) when no `TAVILY_API_KEY` is set.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from html.parser import HTMLParser
import json
import os
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from skein.tools.registry import ToolSpec

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
DDG_HTML_URL = "https://html.duckduckgo.com/html/"
DEFAULT_MAX_RESULTS = 5
MAX_ALLOWED_RESULTS = 10
MAX_SNIPPET_CHARS = 600
ALLOWED_TOPICS = frozenset({"general", "news"})
ALLOWED_TIME_RANGES = frozenset({"day", "week", "month", "year"})

SearchFetchFn = Callable[[str], str]
TavilyFetchFn = Callable[[dict[str, Any], str], dict[str, Any]]
_WS_RE = re.compile(r"\s+")


def _cap_snippet(text: str, max_chars: int = MAX_SNIPPET_CHARS) -> str:
    """Collapse whitespace and cap snippet length cleanly so tool outputs stay lean."""
    cleaned = _WS_RE.sub(" ", text).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max(1, max_chars - 3)]
    last_space = cut.rfind(" ")
    if last_space > len(cut) // 2:
        cut = cut[:last_space]
    return cut.rstrip() + "..."


def _redact_key(message: str, api_key: str) -> str:
    if api_key:
        return message.replace(api_key, "[REDACTED]")
    return message


def _default_tavily_fetch(
    payload: dict[str, Any],
    api_key: str,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        TAVILY_SEARCH_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "skein-harness/0.1",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read(512_000).decode("utf-8", errors="replace")
        return json.loads(raw)


def _unwrap_ddg_url(href: str) -> str:
    """Decode DuckDuckGo redirect links (`//duckduckgo.com/l/?uddg=...`) cleanly."""
    raw = href.strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urllib.parse.urlparse(raw)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = qs.get("uddg")
        if target and target[0]:
            return target[0]
    return raw


class _DDGHtmlParser(HTMLParser):
    """Extract clean result title, URL, and snippet tuples from DDG HTML search."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._title_parts: list[str] = []
        self._snippet_parts: list[str] = []
        self._current_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            self._in_title = True
            self._title_parts = []
            self._current_url = _unwrap_ddg_url(attr_map.get("href") or "")
        elif "result__snippet" in classes:
            self._in_snippet = True
            self._snippet_parts = []

    def handle_endtag(self, tag: str) -> None:
        if self._in_title and tag == "a":
            self._in_title = False
            title = _WS_RE.sub(" ", "".join(self._title_parts)).strip()
            if title and self._current_url:
                self.results.append(
                    {"title": title, "url": self._current_url, "snippet": ""}
                )
        elif self._in_snippet and tag in ("a", "div", "span", "td"):
            self._in_snippet = False
            snippet = _WS_RE.sub(" ", "".join(self._snippet_parts)).strip()
            if snippet and self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        elif self._in_snippet:
            self._snippet_parts.append(data)


def _default_ddg_html_fetch(query: str, timeout_s: float = 15.0) -> str:
    body = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        DDG_HTML_URL,
        data=body,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) skein-harness/0.1",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return resp.read(512_000).decode("utf-8", errors="replace")


def _try_ddgs_package(query: str, max_results: int) -> list[dict[str, str]] | None:
    """Use installed `ddgs` or `duckduckgo_search` package if present."""
    ddgs_cls = None
    try:
        from ddgs import DDGS  # type: ignore[import-not-found]

        ddgs_cls = DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS  # type: ignore[import-not-found]

            ddgs_cls = DDGS
        except ImportError:
            return None

    raw_rows = list(ddgs_cls().text(query, max_results=max_results))
    cleaned: list[dict[str, str]] = []
    for row in raw_rows[:max_results]:
        if not isinstance(row, Mapping):
            continue
        title = _WS_RE.sub(" ", str(row.get("title", ""))).strip()
        url = str(row.get("href", row.get("url", ""))).strip()
        snippet = _cap_snippet(str(row.get("body", row.get("snippet", ""))))
        if title and url:
            cleaned.append({"title": title, "url": url, "snippet": snippet})
    return cleaned


def web_search(
    query: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    *,
    topic: str = "general",
    time_range: str | None = None,
    api_key: str | None = None,
    tavily_fetch: TavilyFetchFn | None = None,
    http_fetch: SearchFetchFn | None = None,
) -> dict[str, Any]:
    """Search the web via Tavily (when configured) or DuckDuckGo fallback."""
    cleaned_query = query.strip()
    if not cleaned_query:
        return {"error": "Search query must be a non-empty string."}

    clean_topic = (topic or "general").strip().lower()
    if clean_topic not in ALLOWED_TOPICS:
        return {"error": f"Invalid topic '{topic}'. Expected 'general' or 'news'."}

    clean_time_range = (
        time_range.strip().lower()
        if isinstance(time_range, str) and time_range.strip()
        else None
    )
    if clean_time_range is not None and clean_time_range not in ALLOWED_TIME_RANGES:
        return {
            "error": (
                f"Invalid time_range '{time_range}'. "
                "Expected 'day', 'week', 'month', 'year', or null."
            )
        }

    limit = max(1, min(int(max_results), MAX_ALLOWED_RESULTS))

    resolved_key = (
        api_key if api_key is not None else os.environ.get("TAVILY_API_KEY", "")
    ).strip()
    use_tavily = (tavily_fetch is not None) or (bool(resolved_key) and http_fetch is None)

    if use_tavily:
        payload: dict[str, Any] = {
            "query": cleaned_query,
            "topic": clean_topic,
            "search_depth": "basic",
            "max_results": limit,
        }
        if clean_time_range is not None:
            payload["time_range"] = clean_time_range
        if clean_topic == "news":
            payload["include_published_date"] = True

        t_fetcher = tavily_fetch or _default_tavily_fetch
        try:
            data = t_fetcher(payload, resolved_key)
        except urllib.error.HTTPError as exc:
            return {"error": f"Web search request failed (HTTP {exc.code})."}
        except Exception as exc:
            return {"error": f"Web search request failed: {_redact_key(str(exc), resolved_key)}"}

        raw_results = data.get("results", []) if isinstance(data, Mapping) else []
        results: list[dict[str, Any]] = []
        if isinstance(raw_results, list):
            for item in raw_results[:limit]:
                if not isinstance(item, Mapping):
                    continue
                title = _WS_RE.sub(" ", str(item.get("title", ""))).strip()
                url = str(item.get("url", "")).strip()
                snippet = _cap_snippet(str(item.get("content", item.get("snippet", ""))))
                raw_pub = item.get("published_date")
                published_date = (
                    str(raw_pub).strip()
                    if isinstance(raw_pub, str) and raw_pub.strip()
                    else None
                )
                if title and url:
                    results.append(
                        {
                            "title": title,
                            "url": url,
                            "snippet": snippet,
                            "published_date": published_date,
                        }
                    )

        return {
            "provider": "tavily",
            "query": cleaned_query,
            "topic": clean_topic,
            "result_count": len(results),
            "results": results,
        }

    # DuckDuckGo fallback: prefer `ddgs` package when running live and available;
    # use injected `http_fetch` directly in offline tests.
    if http_fetch is None:
        try:
            pkg_results = _try_ddgs_package(cleaned_query, limit)
            if pkg_results is not None:
                return {
                    "provider": "duckduckgo",
                    "query": cleaned_query,
                    "result_count": len(pkg_results),
                    "results": pkg_results,
                }
        except Exception:
            # Fall through cleanly to the stdlib HTML endpoint if ddgs fails transiently.
            pass

    fetcher = http_fetch or _default_ddg_html_fetch
    try:
        html_text = fetcher(cleaned_query)
    except urllib.error.HTTPError as exc:
        return {"error": f"Web search request failed (HTTP {exc.code})."}
    except Exception as exc:
        return {"error": f"Web search request failed: {exc}"}

    if "anomaly-modal" in html_text or "bots use DuckDuckGo" in html_text:
        return {
            "error": (
                "DuckDuckGo temporarily rate-limited this request. "
                "Try again shortly or configure TAVILY_API_KEY."
            )
        }

    parser = _DDGHtmlParser()
    parser.feed(html_text)
    results_ddg = parser.results[:limit]
    return {
        "provider": "duckduckgo",
        "query": cleaned_query,
        "result_count": len(results_ddg),
        "results": results_ddg,
    }


def make_web_search_tool(
    *,
    http_fetch: SearchFetchFn | None = None,
    tavily_fetch: TavilyFetchFn | None = None,
    api_key: str | None = None,
) -> ToolSpec:
    """Build the ToolSpec for `web_search`."""

    def _handler(args: Mapping[str, Any]) -> dict[str, Any]:
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return {"error": "'query' must be a non-empty string."}
        raw_max = args.get("max_results")
        max_results = DEFAULT_MAX_RESULTS if raw_max is None else int(raw_max)
        raw_topic = args.get("topic")
        topic = (
            raw_topic.strip()
            if isinstance(raw_topic, str) and raw_topic.strip()
            else "general"
        )
        raw_time_range = args.get("time_range")
        time_range = (
            raw_time_range.strip()
            if isinstance(raw_time_range, str) and raw_time_range.strip()
            else None
        )
        return web_search(
            query,
            max_results=max_results,
            topic=topic,
            time_range=time_range,
            api_key=api_key,
            tavily_fetch=tavily_fetch,
            http_fetch=http_fetch,
        )

    return ToolSpec(
        name="web_search",
        description=(
            "Search the web for current information, news, facts, or lookups. "
            "Supports general or news topics and optional recency filters; returns clean titles, snippets, and URLs."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string.",
                },
                "max_results": {
                    "type": ["integer", "null"],
                    "description": "Number of results to return (1 to 10; pass null for default 5).",
                },
                "topic": {
                    "type": ["string", "null"],
                    "enum": ["general", "news", None],
                    "description": "Search topic: 'general' or 'news' (pass null for default 'general').",
                },
                "time_range": {
                    "type": ["string", "null"],
                    "enum": ["day", "week", "month", "year", None],
                    "description": "Optional recency filter: 'day', 'week', 'month', 'year', or null.",
                },
            },
            "required": ["query", "max_results", "topic", "time_range"],
            "additionalProperties": False,
        },
        handler=_handler,
    )
