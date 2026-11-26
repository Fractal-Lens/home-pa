"""Clean, token-capped webpage reader tool (pure Python stdlib).

Fetches public HTTP/HTTPS pages (accepting full URLs or bare domains), strips
scripts/styles/nav/footer clutter, enforces redirect-safe SSRF protection, and
falls back selectively to the Tavily Extract API when a public page blocks direct
fetching or returns an empty JavaScript shell.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from html.parser import HTMLParser
import ipaddress
import json
import os
import re
import socket
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from skein.tools.registry import ToolSpec

DEFAULT_MAX_CHARS = 6000
MAX_DOWNLOAD_BYTES = 512_000
MAX_TAVILY_RESPONSE_BYTES = 1_048_576
TAVILY_EXTRACT_URL = "https://api.tavily.com/extract"
_TAVILY_FALLBACK_HTTP_CODES = frozenset({401, 403, 406, 429, 500, 502, 503})
_MIN_DIRECT_HTML_CHARS = 120

_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "svg",
        "nav",
        "header",
        "footer",
        "aside",
        "form",
        "iframe",
        "template",
        "canvas",
    }
)
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "tr",
        "br",
        "blockquote",
        "pre",
    }
)
_ALLOWED_CONTENT_PREFIXES = (
    "text/",
    "application/xhtml+xml",
    "application/json",
    "application/xml",
)

_HORIZ_WS = re.compile(r"[ \t]+")
_MULTI_NL = re.compile(r"\n{3,}")
_ANY_WS = re.compile(r"\s")

PageFetchFn = Callable[[str], tuple[str, str, str]]  # (final_url, content_type, text_body)
TavilyExtractFn = Callable[[dict[str, Any], str], dict[str, Any]]


def _redact_key(message: str, api_key: str) -> str:
    if api_key:
        return message.replace(api_key, "[REDACTED]")
    return message


def _normalize_url(url: str) -> str | None:
    """Normalize a full http/https URL or bare domain into an http/https URL, or return None."""
    raw = url.strip()
    if not raw or _ANY_WS.search(raw):
        return None

    if "://" in raw:
        try:
            parsed = urllib.parse.urlparse(raw)
            _ = parsed.port
        except ValueError:
            return None
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc or not parsed.hostname:
            return None
        return raw

    # Reject protocol-relative inputs like //example.com
    if raw.startswith("//"):
        return None

    # Inspect the authority segment before any '/', '?', or '#'.
    authority = re.split(r"[/?#]", raw, maxsplit=1)[0]
    if not authority:
        return None

    if authority.startswith("["):
        # Allow bracketed IPv6 literals ([::1] or [::1]:8000) so _is_blocked_host handles them.
        close_idx = authority.find("]")
        if close_idx == -1:
            return None
        remainder = authority[close_idx + 1 :]
        if remainder:
            if not remainder.startswith(":"):
                return None
            port_str = remainder[1:]
            if not port_str.isdigit() or not (1 <= int(port_str) <= 65535):
                return None
    elif ":" in authority:
        # Reject explicit non-HTTP URI schemes (javascript:, data:, mailto:, etc.),
        # while allowing bare host:port like localhost:8000 or example.com:8443.
        host_part, port_part = authority.split(":", 1)
        if not host_part or not port_part.isdigit() or not (1 <= int(port_part) <= 65535):
            return None

    candidate = f"https://{raw}"
    try:
        parsed = urllib.parse.urlparse(candidate)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        return None
    return candidate


class _CleanTextExtractor(HTMLParser):
    """Strip HTML markup, scripts, styles, and navigation chrome into clean prose."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t in _BLOCK_TAGS:
            self._text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t in _BLOCK_TAGS:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self._title_parts.append(data)
        else:
            self._text_parts.append(data)

    @property
    def title(self) -> str:
        return _HORIZ_WS.sub(" ", "".join(self._title_parts)).strip()

    @property
    def text(self) -> str:
        raw = "".join(self._text_parts).replace("\r\n", "\n").replace("\r", "\n")
        lines = [_HORIZ_WS.sub(" ", line).strip() for line in raw.split("\n")]
        collapsed = _MULTI_NL.sub("\n\n", "\n".join(lines)).strip()
        return collapsed


def _is_blocked_host(hostname: str, *, resolve_dns: bool) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1].strip()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return True

    def _ip_is_non_public(ip_str: str) -> bool:
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        return (
            not addr.is_global
            or addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        )

    if _ip_is_non_public(host):
        return True

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            # Fail closed if DNS resolution fails.
            return True
        if not infos:
            return True
        for info in infos:
            sockaddr = info[4]
            if not sockaddr or _ip_is_non_public(str(sockaddr[0])):
                return True
    return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTP redirect handler that blocks SSRF targets and caps hops BEFORE connecting."""

    def __init__(self, *, max_redirects: int = 5) -> None:
        super().__init__()
        self._max_redirects = max_redirects
        self._redirects_seen = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        self._redirects_seen += 1
        if self._redirects_seen > self._max_redirects:
            raise urllib.error.URLError(
                f"Blocked redirect: exceeded maximum of {self._max_redirects} redirects."
            )
        resolved_url = urllib.parse.urljoin(req.full_url, newurl)
        parsed = urllib.parse.urlparse(resolved_url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise urllib.error.URLError(
                f"Blocked redirect to disallowed URL scheme '{parsed.scheme}'."
            )
        target_host = parsed.hostname or ""
        if _is_blocked_host(target_host, resolve_dns=True):
            raise urllib.error.URLError(
                "Blocked redirect to local or private network address."
            )
        return super().redirect_request(req, fp, code, msg, headers, resolved_url)


def _default_page_fetch(url: str, timeout_s: float = 15.0) -> tuple[str, str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) skein-harness/0.1",
            "Accept": "text/html,text/plain,application/xhtml+xml;q=0.9,*/*;q=0.1",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler(max_redirects=5))
    with opener.open(req, timeout=timeout_s) as resp:
        final_url = resp.geturl()
        content_type = resp.headers.get("Content-Type", "text/html").split(";", 1)[0].strip().lower()
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read(MAX_DOWNLOAD_BYTES)
        body = raw.decode(charset, errors="replace")
        return final_url, content_type, body


def _default_tavily_extract(
    payload: dict[str, Any],
    api_key: str,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        TAVILY_EXTRACT_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "skein-harness/0.1",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read(MAX_TAVILY_RESPONSE_BYTES).decode("utf-8", errors="replace")
        return json.loads(raw)


def _truncate_cleanly(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    cut = text[:max_chars]
    last_space = cut.rfind(" ")
    if last_space > max_chars // 2:
        cut = cut[:last_space]
    return cut.rstrip() + " ...", True


def _run_tavily_extract(
    raw_url: str,
    *,
    max_chars: int,
    api_key: str,
    tavily_extract: TavilyExtractFn | None,
    fallback_title: str = "",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "urls": [raw_url],
        "extract_depth": "basic",
        "format": "markdown",
        "include_images": False,
    }
    extractor_fn = tavily_extract or _default_tavily_extract
    try:
        data = extractor_fn(payload, api_key)
    except urllib.error.HTTPError as exc:
        return {"error": f"Tavily extract request failed (HTTP {exc.code})."}
    except Exception as exc:
        return {"error": f"Tavily extract request failed: {_redact_key(str(exc), api_key)}"}

    if not isinstance(data, Mapping):
        return {"error": "Tavily extract returned an invalid response."}

    results = data.get("results")
    if isinstance(results, list) and results and isinstance(results[0], Mapping):
        first = results[0]
        raw_content = first.get("raw_content")
        if isinstance(raw_content, str):
            normalized = _MULTI_NL.sub(
                "\n\n",
                raw_content.replace("\r\n", "\n").replace("\r", "\n"),
            ).strip()
            if normalized:
                capped, truncated = _truncate_cleanly(normalized, max(200, max_chars))
                extracted_url = str(first.get("url") or raw_url).strip() or raw_url
                extracted_title = _HORIZ_WS.sub(
                    " ",
                    str(first.get("title") or fallback_title or ""),
                ).strip()
                return {
                    "url": extracted_url,
                    "title": extracted_title,
                    "content": capped,
                    "truncated": truncated,
                    "char_count": len(capped),
                    "source": "tavily_extract",
                }

    failed_results = data.get("failed_results")
    if isinstance(failed_results, list) and failed_results:
        first_fail = failed_results[0]
        raw_err = (
            str(first_fail.get("error", ""))
            if isinstance(first_fail, Mapping)
            else str(first_fail)
        ).strip()
        detail = _redact_key(raw_err, api_key) if raw_err else "extraction failed"
        return {"error": f"Failed to extract page via Tavily: {detail}"}

    return {"error": "Failed to extract readable content via Tavily."}


def read_webpage(
    url: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    http_fetch: PageFetchFn | None = None,
    tavily_extract: TavilyExtractFn | None = None,
    tavily_api_key: str | None = None,
) -> dict[str, Any]:
    """Fetch a public webpage (direct first, selective Tavily Extract fallback) and return clean capped text."""
    raw_url = _normalize_url(url)
    if raw_url is None:
        return {
            "error": (
                "URL must be a valid http:// or https:// address or bare domain "
                "(e.g. 'https://example.com' or 'example.com')."
            )
        }

    parsed = urllib.parse.urlparse(raw_url)
    hostname = parsed.hostname or ""
    if _is_blocked_host(hostname, resolve_dns=(http_fetch is None)):
        return {"error": "Refused to fetch local or private network address."}

    resolved_key = (
        tavily_api_key if tavily_api_key is not None else os.environ.get("TAVILY_API_KEY", "")
    ).strip()
    can_use_tavily = (tavily_extract is not None) or (http_fetch is None and bool(resolved_key))

    fetcher = http_fetch or _default_page_fetch
    try:
        final_url, content_type, body = fetcher(raw_url)
    except urllib.error.HTTPError as exc:
        if exc.code in _TAVILY_FALLBACK_HTTP_CODES and can_use_tavily:
            return _run_tavily_extract(
                raw_url,
                max_chars=max_chars,
                api_key=resolved_key,
                tavily_extract=tavily_extract,
            )
        return {"error": f"Failed to fetch URL (HTTP {exc.code})."}
    except Exception as exc:
        # Never fall back to Tavily on SSRF redirect blocks or non-HTTP transport errors.
        return {"error": f"Failed to fetch URL: {exc}"}

    final_host = urllib.parse.urlparse(final_url).hostname or ""
    if _is_blocked_host(final_host, resolve_dns=(http_fetch is None)):
        return {"error": "Redirected to a blocked local or private network address."}

    ct = content_type.split(";", 1)[0].strip().lower()
    if ct and not any(ct.startswith(prefix) for prefix in _ALLOWED_CONTENT_PREFIXES):
        return {"error": f"Unsupported content type '{ct}'; only text and HTML pages can be read."}

    is_html = ct in ("text/html", "application/xhtml+xml", "")
    if is_html:
        extractor = _CleanTextExtractor()
        extractor.feed(body)
        title = extractor.title
        cleaned = extractor.text
    else:
        title = ""
        cleaned = _MULTI_NL.sub("\n\n", body.replace("\r\n", "\n").replace("\r", "\n")).strip()

    if is_html and len(cleaned) < _MIN_DIRECT_HTML_CHARS and can_use_tavily:
        return _run_tavily_extract(
            raw_url,
            max_chars=max_chars,
            api_key=resolved_key,
            tavily_extract=tavily_extract,
            fallback_title=title,
        )

    if not cleaned:
        return {"error": "Page returned no readable text content.", "url": final_url, "title": title}

    capped, truncated = _truncate_cleanly(cleaned, max(200, max_chars))
    return {
        "url": final_url,
        "title": title,
        "content": capped,
        "truncated": truncated,
        "char_count": len(capped),
        "source": "direct",
    }


def make_webpage_tool(
    *,
    http_fetch: PageFetchFn | None = None,
    tavily_extract: TavilyExtractFn | None = None,
    tavily_api_key: str | None = None,
) -> ToolSpec:
    """Build the ToolSpec for `read_webpage`."""

    def _handler(args: Mapping[str, Any]) -> dict[str, Any]:
        url = args.get("url")
        if not isinstance(url, str) or not url.strip():
            return {"error": "'url' must be a non-empty http/https URL or bare domain."}
        return read_webpage(
            url,
            http_fetch=http_fetch,
            tavily_extract=tavily_extract,
            tavily_api_key=tavily_api_key,
        )

    return ToolSpec(
        name="read_webpage",
        description=(
            "Fetch a public webpage (full http/https URL or bare domain), strip scripts and "
            "navigation clutter, and return clean readable text capped safely for chat."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": (
                        "Public webpage URL or bare domain (e.g. 'https://example.com/article' "
                        "or 'example.com/article')."
                    ),
                }
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        handler=_handler,
    )
