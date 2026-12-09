"""Ingress trust boundary for Skein.

Normalizes whitespace and line endings, rejects illegal characters or oversize
UTF-8 payloads, and passes markup / template tokens through unmodified as data.
"""

from __future__ import annotations

import re

from skein.errors import SkeinInputError

MAX_INPUT_BYTES = 16_384

_HORIZ_WS = re.compile(r"[ \t]+")
_EXCESS_NEWLINES = re.compile(r"\n{3,}")


class IngressError(SkeinInputError):
    """Raised when raw user input is rejected at the ingress boundary."""


def _is_forbidden_control_char(ch: str) -> bool:
    """Return True for C0 control chars (except TAB and LF) and DEL (U+007F)."""
    code = ord(ch)
    return (code < 0x20 and ch not in ("\t", "\n")) or code == 0x7F


def scrub_reply_text(text: str) -> str:
    """Normalize CRLF/CR to LF and remove C0 control chars (keeping TAB/LF) and DEL."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in normalized if not _is_forbidden_control_char(ch))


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
        code = ord(ch)
        if code == 0:
            raise IngressError("input contains NUL control character")
        if 0xD800 <= code <= 0xDFFF:
            raise IngressError(f"input contains illegal Unicode surrogate 0x{code:04x}")
        if code in (0xFFFE, 0xFFFF):
            raise IngressError(f"input contains illegal XML noncharacter 0x{code:04x}")
        if _is_forbidden_control_char(ch):
            raise IngressError(f"input contains illegal control character 0x{code:02x}")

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
