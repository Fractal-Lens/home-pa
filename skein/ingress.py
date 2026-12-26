"""Checks every message before it can reach the model or the ledger.

Normalizes whitespace and line endings, rejects illegal characters or oversize
UTF-8 payloads, and passes markup / template tokens through unmodified as data.
It also cleans control characters and stray reply tags out of the model's replies.
"""

from __future__ import annotations

import re

from skein.errors import SkeinInputError

MAX_INPUT_BYTES = 16_384

_HORIZ_WS = re.compile(r"[ \t]+")
_EXCESS_NEWLINES = re.compile(r"\n{3,}")
_DAMAGED_OPEN_EMISSION_RE = re.compile(
    r"^(\s*<emission)(?![A-Za-z0-9_:-]*/?>)",
    re.IGNORECASE,
)
_TRAILING_DAMAGED_CLOSE_RE = re.compile(r"</emission$", re.IGNORECASE)
_WRAPPER_TAG_RE = re.compile(r"<(/?)(?:emission|em)>", re.IGNORECASE)


class IngressError(SkeinInputError):
    """Raised when raw user input is rejected at the ingress boundary."""


def _disallowed_char_reason(ch: str) -> str | None:
    """Return an error reason if `ch` is a disallowed control char, lone surrogate, or XML noncharacter."""
    code = ord(ch)
    if code == 0:
        return "input contains NUL control character"
    if 0xD800 <= code <= 0xDFFF:
        return f"input contains illegal Unicode surrogate 0x{code:04x}"
    if code in (0xFFFE, 0xFFFF):
        return f"input contains illegal XML noncharacter 0x{code:04x}"
    if (code < 0x20 and ch not in ("\t", "\n")) or code == 0x7F:
        return f"input contains illegal control character 0x{code:02x}"
    return None


def scrub_reply_text(text: str) -> str:
    """Normalize CRLF/CR to LF and remove disallowed control chars, lone surrogates, and U+FFFE/U+FFFF."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in normalized if _disallowed_char_reason(ch) is None)


def repair_damaged_opening_tag(text: str) -> str:
    """Restore a missing `>` on a leading `<emission` tag, leaving complete or longer tags alone."""
    return _DAMAGED_OPEN_EMISSION_RE.sub(r"\1>", text, count=1)


def strip_stray_reply_tags(text: str) -> str:
    """Strip whitespace and remove damaged or unmatched wrapper tags at either end of `text`.

    Wrapper tags are `<emission>`, `</emission>`, `<em>`, and `</em>` (case-insensitive,
    treated as interchangeable when pairing). Matched pairs and inline tags are kept whole.
    """
    cleaned = text
    while True:
        cleaned = cleaned.strip()
        if not cleaned:
            return ""
        leading_damaged = _DAMAGED_OPEN_EMISSION_RE.match(cleaned)
        if leading_damaged is not None:
            cleaned = cleaned[leading_damaged.end() :]
            continue
        trailing_damaged = _TRAILING_DAMAGED_CLOSE_RE.search(cleaned)
        if trailing_damaged is not None:
            cleaned = cleaned[: trailing_damaged.start()]
            continue

        tags = list(_WRAPPER_TAG_RE.finditer(cleaned))
        if not tags:
            return cleaned

        stack: list[int] = []
        unmatched: set[int] = set()
        for idx, match in enumerate(tags):
            if match.group(1):
                if stack:
                    stack.pop()
                else:
                    unmatched.add(idx)
            else:
                stack.append(idx)
        unmatched.update(stack)

        if 0 in unmatched and tags[0].start() == 0:
            cleaned = cleaned[tags[0].end() :]
            continue
        last_idx = len(tags) - 1
        if last_idx in unmatched and tags[last_idx].end() == len(cleaned):
            cleaned = cleaned[: tags[last_idx].start()]
            continue
        return cleaned


def normalize(raw: str, *, max_bytes: int = MAX_INPUT_BYTES) -> str:
    """Validate and normalize raw user text.

    Rules:
    - Normalizes CRLF/CR line endings to LF.
    - Rejects NUL, C0 control characters (except TAB and LF), and DEL.
    - Collapses runs of horizontal whitespace per line and caps blank lines.
    - Rejects empty text after stripping and payloads exceeding `max_bytes` UTF-8 bytes.
    - Never strips, escapes, or filters markup or prompt-injection strings;
      structural safety is enforced at XML serialization time in `skein.canon`.
    """
    if not isinstance(raw, str):
        raise IngressError("input must be a string")

    text = raw.replace("\r\n", "\n").replace("\r", "\n")

    for ch in text:
        reason = _disallowed_char_reason(ch)
        if reason is not None:
            raise IngressError(reason)

    lines = [_HORIZ_WS.sub(" ", line).strip(" ") for line in text.split("\n")]
    cleaned = _EXCESS_NEWLINES.sub("\n\n", "\n".join(lines)).strip("\n ")

    if not cleaned:
        raise IngressError("empty input")

    try:
        encoded_len = len(cleaned.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise IngressError(f"input cannot be encoded as valid UTF-8: {exc}") from exc
    if encoded_len > max_bytes:
        raise IngressError(f"input exceeds {max_bytes} UTF-8 bytes ({encoded_len} bytes)")

    return cleaned
