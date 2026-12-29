"""Talks to OpenAI: sends the prompt, runs the tool calls, and returns the reply.

This is Skein's NarratorSeat for OpenAI's Responses API, and it keeps no conversation of
its own. SkeinLite is optimized for OpenAI; other providers or OpenRouter get their own
seat files implementing NarratorSeat, each with its own caching rules.

Zero third-party dependencies (stdlib urllib + json only) so `python app.py` and
`python chat.py` run directly without extra packages:
- Default model: `gpt-6-luna`
- Configures Standard speed via `service_tier="default"` (overridable via
  `OPENAI_SERVICE_TIER`, overriding any project-level Fast default),
  `reasoning={"effort": "low"}` (no summary), and `text={"verbosity": "medium"}`
- Sends frozen half (P0-P3) as `input[0]` (`role="developer"`, one `input_text` block)
- Sends moving half (P4) as `input[1:]` (`role="user"`, one message with one `input_text`
  block per finished exchange, followed by the live tail alone as the final user message)
- Adds explicit prompt-cache markers (`prompt_cache_options` + `prompt_cache_breakpoint`
  on the developer block and the last two finished exchange messages, always at a message end)
  when supported (`OPENAI_CACHE_MARKERS=auto|on|off`, `OPENAI_CACHE_TTL=30m|12h`)
- Always sets `store: false` so Skein's ledger stays the sole source of truth
- Supports stateless function-tool loops (`function_call` -> local ToolRegistry
  -> `function_call_output`) while keeping developer, history, and `tools` 100% frozen across rounds
- Passes an opaque `prompt_cache_key` derived strictly from `frozen_fingerprint`
- Extracts `<emission>...</emission>` with bounded retries
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import email.utils
import json
import math
import os
import re
import time
from typing import Any
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from skein.canon import canonicalize, parse as parse_xml
from skein.ingress import repair_damaged_opening_tag, strip_stray_reply_tags
from skein.tools.registry import ToolRegistry
from skein.viewport import Viewport

DEFAULT_MODEL = "gpt-6-luna"
SMALL_MODELS = ("gpt-6-luna",)
DEFAULT_SERVICE_TIER = "default"
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_VERBOSITY = "medium"
VALID_VERBOSITIES = ("low", "medium", "high")
DEFAULT_MAX_OUTPUT_TOKENS = 2000
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_API_BASE = "https://api.openai.com/v1"
DEFAULT_CACHE_MARKERS = "auto"
DEFAULT_CACHE_TTL = "30m"
VALID_CACHE_MARKERS = ("auto", "on", "off")
VALID_CACHE_TTLS = ("30m", "12h")
_AUTO_CACHE_MARKER_PREFIXES = ("gpt-6", "gpt-5.6")

_EMISSION_RE = re.compile(r"<emission>(.*?)</emission>", re.DOTALL | re.IGNORECASE)
_EMISSION_TAG_TOKEN_RE = re.compile(r"<(/?)emission>", re.IGNORECASE)
_EM_WRAPPER_RE = re.compile(
    r"^\s*<(?:emission|em)>(.*?)</(?:emission|em)>\s*$",
    re.DOTALL | re.IGNORECASE,
)
_OPEN_EMISSION_TAG_RE = re.compile(r"<(?:emission|em)>", re.IGNORECASE)
_CAPPED_CONTINUE_LINE = '(I stopped there — say "continue" for more.)'
_CAPPED_EMPTY_ERROR = (
    "The reply hit its length limit before any text came through. "
    "Send skein: long, then ask again."
)
_TIMEOUT_ERROR = "The model took too long to answer."

TransportFn = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


def resolve_model_name(
    cli_model: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Resolve the model name using the same precedence as OpenAINarratorSeat.__init__."""
    env = os.environ if environ is None else environ
    return (cli_model or env.get("OPENAI_MODEL") or "").strip() or DEFAULT_MODEL


def check_model_allowed(
    model: str,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Check whether a model is on SMALL_MODELS or explicitly permitted via MODEL_OVERRIDE.

    Returns False when the model is on SMALL_MODELS (no override needed), True when
    MODEL_OVERRIDE matches the model exactly, and raises ValueError otherwise.
    """
    clean_model = model.strip()
    if clean_model in SMALL_MODELS:
        return False
    env = os.environ if environ is None else environ
    override = (env.get("MODEL_OVERRIDE") or "").strip()
    if clean_model and override == clean_model:
        return True
    listed = ", ".join(SMALL_MODELS)
    raise ValueError(
        f'Model "{clean_model}" is not on the small-model list ({listed}). '
        f"To use it anyway, set MODEL_OVERRIDE={clean_model} in .env."
    )


@dataclass(frozen=True)
class UsageStats:
    """Token, cache, and tool telemetry from the most recent OpenAI Responses turn."""

    model: str
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    prompt_cache_key: str
    emission_tagged: bool
    tool_calls: tuple[str, ...] = ()
    cache_write_tokens: int = 0
    service_tier: str = DEFAULT_SERVICE_TIER


def _extract_balanced_emission(raw_text: str) -> str | None:
    """Return text inside the first balanced <emission>...</emission> pair, or None."""
    content_start: int | None = None
    depth = 0
    for match in _EMISSION_TAG_TOKEN_RE.finditer(raw_text):
        is_closing = bool(match.group(1))
        if content_start is None:
            if not is_closing:
                content_start = match.end()
                depth = 1
            continue
        if is_closing:
            depth -= 1
            if depth == 0:
                return raw_text[content_start : match.start()]
        else:
            depth += 1
    return None


def extract_emission(raw_text: str, *, allow_unbalanced: bool = True) -> str | None:
    """Extract the inner prose from <emission>...</emission> (or whole-reply <em>...</em> shorthand)."""
    raw_text = repair_damaged_opening_tag(raw_text)
    inner = _extract_balanced_emission(raw_text)
    if inner is None:
        match = (
            (_EMISSION_RE.search(raw_text) if allow_unbalanced else None)
            or _EM_WRAPPER_RE.match(raw_text)
        )
        if not match:
            return None
        inner = match.group(1)
    inner = inner.strip()
    nested = _EM_WRAPPER_RE.match(inner)
    if nested:
        inner = nested.group(1).strip()
    return inner if inner else None


def _extract_output_text(response_json: dict[str, Any]) -> str:
    """Read assistant output text from an OpenAI /v1/responses payload."""
    chunks: list[str] = []
    for item in response_json.get("output", []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if isinstance(part, dict) and part.get("type") == "output_text":
                text = part.get("text")
                if isinstance(text, str):
                    chunks.append(text)
    if chunks:
        return "\n".join(chunks).strip()
    top_text = response_json.get("output_text")
    return top_text.strip() if isinstance(top_text, str) else ""


def _extract_refusal_text(response_json: dict[str, Any]) -> str:
    """Read assistant refusal text from an OpenAI /v1/responses payload."""
    chunks: list[str] = []
    for item in response_json.get("output", []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if isinstance(part, dict) and part.get("type") == "refusal":
                text = part.get("refusal")
                if isinstance(text, str) and text.strip():
                    chunks.append(text.strip())
    return "\n".join(chunks).strip()


def _parse_retry_after(headers: Any) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into delay seconds."""
    if headers is None:
        return None
    raw: Any = None
    if hasattr(headers, "get"):
        raw = headers.get("Retry-After")
        if raw is None:
            raw = headers.get("retry-after")
        if raw is None and hasattr(headers, "items"):
            for k, v in headers.items():
                if isinstance(k, str) and k.lower() == "retry-after":
                    raw = v
                    break
    if not isinstance(raw, str) or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        return max(0.0, float(cleaned))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError, OverflowError):
        return None


def _extract_function_calls(response_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect any `function_call` output items returned by `/v1/responses`."""
    calls: list[dict[str, Any]] = []
    for item in response_json.get("output", []):
        if isinstance(item, dict) and item.get("type") == "function_call":
            calls.append(item)
    return calls


def _replayable_output_items(response_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract items that must be replayed in stateless (`store: false`) tool loops."""
    items: list[dict[str, Any]] = []
    for item in response_json.get("output", []):
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type == "reasoning" and item.get("encrypted_content"):
            replayed: dict[str, Any] = {
                "type": "reasoning",
                "encrypted_content": item["encrypted_content"],
                "summary": item.get("summary", []),
            }
            if item.get("id"):
                replayed["id"] = item["id"]
            items.append(replayed)
        elif item_type == "function_call":
            fc: dict[str, Any] = {
                "type": "function_call",
                "call_id": item.get("call_id", ""),
                "name": item.get("name", ""),
                "arguments": item.get("arguments", "{}"),
            }
            if item.get("id"):
                fc["id"] = item["id"]
            items.append(fc)
    return items


def _group_turn_elements(turn_elems: list[ET.Element]) -> list[str]:
    """Group canonical `<turn>` XML strings into completed turns (user + assistant)."""
    groups: list[str] = []
    idx = 0
    total = len(turn_elems)
    while idx < total:
        elem = turn_elems[idx]
        chunk = canonicalize(elem).decode("utf-8")
        if (
            elem.attrib.get("role") == "user"
            and idx + 1 < total
            and turn_elems[idx + 1].attrib.get("role") == "assistant"
        ):
            chunk += canonicalize(turn_elems[idx + 1]).decode("utf-8")
            idx += 2
        else:
            idx += 1
        groups.append(chunk)
    return groups


def _split_p4_blocks(moving_half_bytes: bytes) -> tuple[list[str], int]:
    """Split canonical P4 bytes into `input_text` blocks at completed-turn boundaries.

    Returns `(blocks, completed_turn_count)` where the first `completed_turn_count`
    blocks cover `<p4><recent_turns>` plus each completed turn and the final block
    covers `</recent_turns>` plus everything after it (or all of `moving_half`
    when there are zero completed turns). Raises ValueError if joined blocks do not
    reconstruct `moving_half` byte-for-byte.
    """
    moving_half = moving_half_bytes.decode("utf-8")
    p4_elem = parse_xml(moving_half_bytes)
    p4_children = list(p4_elem)
    if not p4_children or p4_children[0].tag != "recent_turns":
        raise ValueError("P4 moving_half must start with <recent_turns>")

    turn_groups = _group_turn_elements(list(p4_children[0]))
    if not turn_groups:
        blocks = [moving_half]
        if "".join(blocks) != moving_half:
            raise ValueError("Joined P4 blocks do not equal moving_half")
        return blocks, 0

    tail_parts = ["</recent_turns>"]
    for child in p4_children[1:]:
        tail_parts.append(canonicalize(child).decode("utf-8"))
    tail_parts.append("</p4>")
    tail_block = "".join(tail_parts)

    blocks = ["<p4><recent_turns>" + turn_groups[0]]
    blocks.extend(turn_groups[1:])
    blocks.append(tail_block)

    if "".join(blocks) != moving_half:
        raise ValueError("Joined P4 blocks do not equal moving_half")
    return blocks, len(turn_groups)


def _resolve_cache_markers_enabled(model: str, mode: str) -> bool:
    if mode == "on":
        return True
    if mode == "off":
        return False
    return model.lower().startswith(_AUTO_CACHE_MARKER_PREFIXES)


def _is_max_output_tokens_incomplete(response_json: dict[str, Any]) -> bool:
    """Return True when the API stopped early because output hit `max_output_tokens`."""
    if response_json.get("status") != "incomplete":
        return False
    details = response_json.get("incomplete_details")
    return isinstance(details, dict) and details.get("reason") == "max_output_tokens"


def _strip_unclosed_opening_tag(raw_text: str) -> str:
    """If an unclosed `<emission>` or `<em>` tag opened, keep text after the first one
    (stripping any further opening tags directly after it)."""
    raw_text = repair_damaged_opening_tag(raw_text)
    first_match = _OPEN_EMISSION_TAG_RE.search(raw_text)
    if first_match is None:
        return raw_text.strip()
    rest = raw_text[first_match.end() :].lstrip()
    while True:
        nested = _OPEN_EMISSION_TAG_RE.match(rest)
        if nested is None:
            break
        rest = rest[nested.end() :].lstrip()
    return rest.strip()


def _default_transport(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OpenAINarratorSeat:
    """Implements `skein.NarratorSeat` against OpenAI's stateless `/v1/responses` API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        service_tier: str | None = None,
        reasoning_effort: str | None = None,
        verbosity: str | None = None,
        max_output_tokens: int | None = None,
        api_base: str | None = None,
        tool_registry: ToolRegistry | None = None,
        max_tool_rounds: int = 4,
        max_retries: int = 1,
        allow_untagged_fallback: bool = False,
        cache_markers: str | None = None,
        cache_ttl: str | None = None,
        timeout_s: float | None = None,
        transport: TransportFn | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        resolved_key = (api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")).strip()
        if not resolved_key:
            raise RuntimeError(
                "Missing OPENAI_API_KEY. Add OPENAI_API_KEY=sk-... to your local .env file "
                "or set it in your environment."
            )

        self.api_key = resolved_key
        self.model = (model or os.environ.get("OPENAI_MODEL", "")).strip() or DEFAULT_MODEL
        resolved_tier = (
            service_tier if service_tier is not None else os.environ.get("OPENAI_SERVICE_TIER", "")
        ).strip()
        self.service_tier = resolved_tier or DEFAULT_SERVICE_TIER
        self.reasoning_effort = (reasoning_effort or DEFAULT_REASONING_EFFORT).strip()

        raw_verbosity = verbosity if verbosity is not None else os.environ.get("MODEL_VERBOSITY", "")
        if not isinstance(raw_verbosity, str):
            raise ValueError(
                f"Invalid MODEL_VERBOSITY={raw_verbosity!r}; "
                f"expected one of: {', '.join(VALID_VERBOSITIES)}"
            )
        resolved_verbosity = raw_verbosity.strip().lower() or DEFAULT_VERBOSITY
        if resolved_verbosity not in VALID_VERBOSITIES:
            raise ValueError(
                f"Invalid MODEL_VERBOSITY={resolved_verbosity!r}; "
                f"expected one of: {', '.join(VALID_VERBOSITIES)}"
            )
        self.verbosity = resolved_verbosity

        if max_output_tokens is not None:
            if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int) or max_output_tokens <= 0:
                raise ValueError(
                    f"Invalid MAX_OUTPUT_TOKENS={max_output_tokens!r}; "
                    "expected a positive whole number"
                )
            resolved_max_output_tokens = max_output_tokens
        else:
            raw_max_out = os.environ.get("MAX_OUTPUT_TOKENS", "").strip()
            if not raw_max_out:
                resolved_max_output_tokens = DEFAULT_MAX_OUTPUT_TOKENS
            else:
                try:
                    resolved_max_output_tokens = int(raw_max_out)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid MAX_OUTPUT_TOKENS={raw_max_out!r}; "
                        "expected a positive whole number"
                    ) from exc
                if resolved_max_output_tokens <= 0:
                    raise ValueError(
                        f"Invalid MAX_OUTPUT_TOKENS={raw_max_out!r}; "
                        "expected a positive whole number"
                    )
        self.max_output_tokens = resolved_max_output_tokens

        if timeout_s is not None:
            if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
                raise ValueError(
                    f"Invalid MODEL_TIMEOUT_S={timeout_s!r}; expected a positive number"
                )
            resolved_timeout_s = float(timeout_s)
            if not math.isfinite(resolved_timeout_s) or resolved_timeout_s <= 0:
                raise ValueError(
                    f"Invalid MODEL_TIMEOUT_S={timeout_s!r}; expected a positive number"
                )
        else:
            raw_timeout = os.environ.get("MODEL_TIMEOUT_S", "").strip()
            if not raw_timeout:
                resolved_timeout_s = DEFAULT_TIMEOUT_S
            else:
                try:
                    resolved_timeout_s = float(raw_timeout)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid MODEL_TIMEOUT_S={raw_timeout!r}; expected a positive number"
                    ) from exc
                if not math.isfinite(resolved_timeout_s) or resolved_timeout_s <= 0:
                    raise ValueError(
                        f"Invalid MODEL_TIMEOUT_S={raw_timeout!r}; expected a positive number"
                    )

        self.api_base = ((api_base or os.environ.get("OPENAI_API_BASE", "")).strip() or DEFAULT_API_BASE).rstrip("/")

        resolved_markers = (
            cache_markers if cache_markers is not None else os.environ.get("OPENAI_CACHE_MARKERS", "")
        ).strip().lower() or DEFAULT_CACHE_MARKERS
        if resolved_markers not in VALID_CACHE_MARKERS:
            raise ValueError(
                f"Invalid OPENAI_CACHE_MARKERS={resolved_markers!r}; "
                f"expected one of: {', '.join(VALID_CACHE_MARKERS)}"
            )
        resolved_ttl = (
            cache_ttl if cache_ttl is not None else os.environ.get("OPENAI_CACHE_TTL", "")
        ).strip() or DEFAULT_CACHE_TTL
        if resolved_ttl not in VALID_CACHE_TTLS:
            raise ValueError(
                f"Invalid OPENAI_CACHE_TTL={resolved_ttl!r}; "
                f"expected one of: {', '.join(VALID_CACHE_TTLS)}"
            )
        self.cache_markers_mode = resolved_markers
        self.cache_ttl = resolved_ttl
        self.use_cache_markers = _resolve_cache_markers_enabled(self.model, resolved_markers)

        self.tool_registry = tool_registry
        self.max_tool_rounds = max(1, max_tool_rounds)
        self.max_retries = max(0, max_retries)
        self.allow_untagged_fallback = allow_untagged_fallback
        self.timeout_s = resolved_timeout_s
        self._transport = transport
        self._sleep = sleep_fn if sleep_fn is not None else time.sleep
        self.last_usage: UsageStats | None = None
        self.last_error: str | None = None

    def for_turn(self) -> OpenAINarratorSeat:
        """A copy for one turn, so two people's turns can run side by side."""
        return copy.copy(self)

    def _call_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.api_base}/responses"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self._transport is not None:
            return self._transport(url, headers, payload)
        return _default_transport(url, headers, payload, timeout_s=self.timeout_s)

    def _call_with_retry(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        for attempt in range(self.max_retries + 1):
            try:
                response = self._call_api(payload)
                self.last_error = None
                return response
            except urllib.error.HTTPError as exc:
                detail = (
                    exc.read().decode("utf-8", errors="replace").strip()
                    if exc.fp is not None
                    else str(exc.reason)
                )
                self.last_error = f"HTTP {exc.code}: {detail}"
                if exc.code in (429, 500, 502, 503, 504):
                    if attempt < self.max_retries:
                        retry_after = _parse_retry_after(getattr(exc, "headers", None))
                        delay = retry_after if retry_after is not None else float(1 << attempt)
                        self._sleep(delay)
                        continue
                return None
            except TimeoutError:
                self.last_error = _TIMEOUT_ERROR
                return None
            except OSError as exc:
                if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
                    self.last_error = _TIMEOUT_ERROR
                    return None
                self.last_error = str(exc)
                if attempt < self.max_retries:
                    self._sleep(float(1 << attempt))
                    continue
                return None
            except Exception as exc:
                self.last_error = str(exc)
                return None
        return None

    def narrate(self, viewport: Viewport) -> str:
        """Send P0-P3 as `developer` input[0] and P4 as per-exchange `user` messages plus tail; return emission text."""
        return self.narrate_with_tools(viewport, self.tool_registry)

    def narrate_with_tools(
        self,
        viewport: Viewport,
        tool_registry: ToolRegistry | None = None,
    ) -> str:
        """Execute a stateless turn (including any local tool rounds) keeping P0-P3 frozen."""
        self.last_error = None
        self.last_usage = None

        active_registry = tool_registry if tool_registry is not None else self.tool_registry
        tool_schemas = active_registry.openai_schemas() if active_registry is not None else []

        frozen_hex = viewport.frozen_fingerprint.rsplit(":", 1)[-1][:24]
        cache_key = f"skein:narrator:{frozen_hex}"
        frozen_text = viewport.frozen_half.decode("utf-8")

        dev_block: dict[str, Any] = {
            "type": "input_text",
            "text": frozen_text,
        }
        if self.use_cache_markers:
            dev_block["prompt_cache_breakpoint"] = {"mode": "explicit"}

        p4_blocks, completed_turns = _split_p4_blocks(viewport.moving_half)
        marked_indices = (
            set(range(max(0, completed_turns - 2), completed_turns))
            if self.use_cache_markers
            else set()
        )
        input_items: list[dict[str, Any]] = [
            {
                "role": "developer",
                "content": [dev_block],
            }
        ]
        for idx, text in enumerate(p4_blocks):
            block: dict[str, Any] = {
                "type": "input_text",
                "text": text,
            }
            if idx in marked_indices:
                block["prompt_cache_breakpoint"] = {"mode": "explicit"}
            input_items.append(
                {
                    "role": "user",
                    "content": [block],
                }
            )

        total_in = 0
        total_cached = 0
        total_cache_write = 0
        total_out = 0
        executed_tools: list[str] = []
        last_raw_text = ""

        def _build_payload(
            items: list[dict[str, Any]],
            *,
            forbid_tools: bool = False,
        ) -> dict[str, Any]:
            body: dict[str, Any] = {
                "model": self.model,
                "input": list(items),
                "max_output_tokens": self.max_output_tokens,
                "service_tier": self.service_tier,
                "reasoning": {"effort": self.reasoning_effort},
                "text": {"verbosity": self.verbosity},
                "store": False,
                "prompt_cache_key": cache_key,
            }
            if self.use_cache_markers:
                body["prompt_cache_options"] = {
                    "mode": "explicit",
                    "ttl": self.cache_ttl,
                }
            if tool_schemas:
                body["tools"] = tool_schemas
                body["include"] = ["reasoning.encrypted_content"]
                if forbid_tools:
                    body["tool_choice"] = "none"
            return body

        for round_idx in range(self.max_tool_rounds + 1):
            forbid_tools = bool(tool_schemas) and round_idx == self.max_tool_rounds
            # When untagged fallback is enabled, never make a second paid call just for missing tags.
            emission_retries_left = 0 if self.allow_untagged_fallback else min(1, self.max_retries)
            while True:
                response_json = self._call_with_retry(
                    _build_payload(input_items, forbid_tools=forbid_tools)
                )
                if response_json is None:
                    return ""

                usage = response_json.get("usage") or {}
                in_details = usage.get("input_tokens_details") or {}
                total_in += int(usage.get("input_tokens") or 0)
                total_cached += int(in_details.get("cached_tokens") or 0)
                total_cache_write += int(in_details.get("cache_write_tokens") or 0)
                total_out += int(usage.get("output_tokens") or 0)
                reported_tier = str(response_json.get("service_tier") or self.service_tier)

                # Capped reply: check before tools so a cut-off response never runs tools
                # or starts another round. Keep visible text + continue line, or report
                # the length-limit error if nothing remains.
                if _is_max_output_tokens_incomplete(response_json):
                    raw_text = _extract_output_text(response_json)
                    extracted = (
                        extract_emission(raw_text, allow_unbalanced=False)
                        if raw_text
                        else None
                    )
                    visible = strip_stray_reply_tags(
                        extracted
                        if extracted is not None
                        else _strip_unclosed_opening_tag(raw_text)
                    )
                    self.last_usage = UsageStats(
                        model=self.model,
                        input_tokens=total_in,
                        cached_tokens=total_cached,
                        output_tokens=total_out,
                        prompt_cache_key=cache_key,
                        emission_tagged=(extracted is not None and bool(visible)),
                        tool_calls=tuple(executed_tools),
                        cache_write_tokens=total_cache_write,
                        service_tier=reported_tier,
                    )
                    if not visible:
                        self.last_error = _CAPPED_EMPTY_ERROR
                        return ""
                    return f"{visible}\n\n{_CAPPED_CONTINUE_LINE}"

                function_calls = _extract_function_calls(response_json)
                if function_calls and active_registry is not None:
                    if round_idx >= self.max_tool_rounds:
                        self.last_error = (
                            f"Could not finish: reached tool call limit "
                            f"({self.max_tool_rounds} rounds)."
                        )
                        return ""
                    # Replay reasoning/function_call items verbatim for stateless store=false loop.
                    input_items.extend(_replayable_output_items(response_json))
                    for fc in function_calls:
                        tool_name = str(fc.get("name", ""))
                        call_id = str(fc.get("call_id", ""))
                        raw_args = fc.get("arguments", "{}")
                        result = active_registry.execute(tool_name, raw_args)
                        executed_tools.append(tool_name)
                        input_items.append(
                            {
                                "type": "function_call_output",
                                "call_id": call_id,
                                "output": json.dumps(result, ensure_ascii=False),
                            }
                        )
                    break  # proceed to next round with tool outputs

                # Refusal parts are the model's real answer: return immediately without retrying.
                refusal_text = _extract_refusal_text(response_json)
                if refusal_text:
                    self.last_usage = UsageStats(
                        model=self.model,
                        input_tokens=total_in,
                        cached_tokens=total_cached,
                        output_tokens=total_out,
                        prompt_cache_key=cache_key,
                        emission_tagged=False,
                        tool_calls=tuple(executed_tools),
                        cache_write_tokens=total_cache_write,
                        service_tier=reported_tier,
                    )
                    return refusal_text

                raw_text = _extract_output_text(response_json)
                last_raw_text = raw_text

                # Truly empty reply: never retry (never bill twice); engine reports model_error.
                if not raw_text:
                    self.last_error = "Model returned an empty or untagged reply."
                    self.last_usage = UsageStats(
                        model=self.model,
                        input_tokens=total_in,
                        cached_tokens=total_cached,
                        output_tokens=total_out,
                        prompt_cache_key=cache_key,
                        emission_tagged=False,
                        tool_calls=tuple(executed_tools),
                        cache_write_tokens=total_cache_write,
                        service_tier=reported_tier,
                    )
                    return ""

                emission = extract_emission(raw_text)
                cleaned_emission = (
                    strip_stray_reply_tags(emission) if emission is not None else None
                )
                self.last_usage = UsageStats(
                    model=self.model,
                    input_tokens=total_in,
                    cached_tokens=total_cached,
                    output_tokens=total_out,
                    prompt_cache_key=cache_key,
                    emission_tagged=bool(cleaned_emission),
                    tool_calls=tuple(executed_tools),
                    cache_write_tokens=total_cache_write,
                    service_tier=reported_tier,
                )
                if emission is not None:
                    if cleaned_emission:
                        return cleaned_emission
                    self.last_error = "Model returned an empty or untagged reply."
                    return ""
                if emission_retries_left > 0:
                    emission_retries_left -= 1
                    continue

                if self.allow_untagged_fallback:
                    fallback_text = strip_stray_reply_tags(last_raw_text)
                    if fallback_text:
                        return fallback_text
                self.last_error = "Model returned an empty or untagged reply."
                return ""

        if self.allow_untagged_fallback:
            fallback_text = strip_stray_reply_tags(last_raw_text)
            if fallback_text:
                return fallback_text
        self.last_error = "Model returned an empty or untagged reply."
        return ""
