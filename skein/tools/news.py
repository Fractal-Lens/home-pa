"""Keyless Google News RSS headlines tool (pure Python stdlib).

Fetches current top US headlines or topic search headlines from Google News RSS
using stdlib `urllib.request` and `xml.etree.ElementTree`, capping download size
at 512 KB and timeout at 15 seconds.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import re
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from skein.tools.registry import ToolSpec

GOOGLE_NEWS_TOP_RSS_URL = "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"
GOOGLE_NEWS_SEARCH_RSS_URL = "https://news.google.com/rss/search"
DEFAULT_MAX_RESULTS = 5
MAX_ALLOWED_RESULTS = 10
MAX_RSS_BYTES = 512_000

NewsFetchFn = Callable[[str], str]
_WS_RE = re.compile(r"\s+")


def _default_news_fetch(url: str, timeout_s: float = 15.0) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) skein-harness/0.1",
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.1",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return resp.read(MAX_RSS_BYTES).decode("utf-8", errors="replace")


def _strip_duplicate_source_suffix(title: str, source: str) -> str:
    """Remove trailing ' - Publisher' suffix from title when it duplicates <source>."""
    if not source:
        return title
    for sep in (" - ", " — ", " – "):
        suffix = f"{sep}{source}"
        if title.casefold().endswith(suffix.casefold()):
            trimmed = title[: -len(suffix)].strip()
            if trimmed:
                return trimmed
    return title


def get_news(
    topic: str | None = None,
    max_results: int = DEFAULT_MAX_RESULTS,
    *,
    http_fetch: NewsFetchFn | None = None,
) -> dict[str, Any]:
    """Fetch current top headlines or topic headlines from Google News RSS."""
    clean_topic = _WS_RE.sub(" ", topic).strip() if isinstance(topic, str) and topic.strip() else None
    try:
        limit = max(1, min(int(max_results), MAX_ALLOWED_RESULTS))
    except (TypeError, ValueError):
        limit = DEFAULT_MAX_RESULTS

    if clean_topic is None:
        url = GOOGLE_NEWS_TOP_RSS_URL
    else:
        qs = urllib.parse.urlencode(
            {
                "q": clean_topic,
                "hl": "en-US",
                "gl": "US",
                "ceid": "US:en",
            }
        )
        url = f"{GOOGLE_NEWS_SEARCH_RSS_URL}?{qs}"

    fetcher = http_fetch or _default_news_fetch
    try:
        xml_text = fetcher(url)
    except urllib.error.HTTPError as exc:
        return {"error": f"News feed request failed (HTTP {exc.code})."}
    except Exception as exc:
        return {"error": f"News feed request failed: {exc}"}

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return {"error": f"News feed returned malformed XML: {exc}"}

    articles: list[dict[str, str]] = []
    for item_el in root.findall(".//item"):
        if len(articles) >= limit:
            break
        raw_title = _WS_RE.sub(" ", item_el.findtext("title") or "").strip()
        source_el = item_el.find("source")
        source = _WS_RE.sub(" ", (source_el.text or "")).strip() if source_el is not None else ""
        published = _WS_RE.sub(" ", item_el.findtext("pubDate") or "").strip()
        link = (item_el.findtext("link") or "").strip()
        title = _strip_duplicate_source_suffix(raw_title, source)
        if title and link:
            articles.append(
                {
                    "title": title,
                    "source": source,
                    "published": published,
                    "url": link,
                }
            )

    return {
        "provider": "google_news_rss",
        "topic": clean_topic or "top_headlines",
        "result_count": len(articles),
        "articles": articles,
    }


def make_news_tool(*, http_fetch: NewsFetchFn | None = None) -> ToolSpec:
    """Build the ToolSpec for `get_news`."""

    def _handler(args: Mapping[str, Any]) -> dict[str, Any]:
        raw_topic = args.get("topic")
        topic = str(raw_topic) if isinstance(raw_topic, str) and raw_topic.strip() else None
        raw_max = args.get("max_results")
        max_results = DEFAULT_MAX_RESULTS if raw_max is None else int(raw_max)
        return get_news(topic=topic, max_results=max_results, http_fetch=http_fetch)

    return ToolSpec(
        name="get_news",
        description=(
            "Fetch current top headlines or search recent headlines on a topic via Google News RSS. "
            "Returns clean titles, publisher sources, publish timestamps, and URLs."
        ),
        parameters={
            "type": "object",
            "properties": {
                "topic": {
                    "type": ["string", "null"],
                    "description": "Optional news topic or keyword query; pass null for top US headlines.",
                },
                "max_results": {
                    "type": ["integer", "null"],
                    "description": "Number of headlines to return (1 to 10; pass null for default 5).",
                },
            },
            "required": ["topic", "max_results"],
            "additionalProperties": False,
        },
        handler=_handler,
    )
