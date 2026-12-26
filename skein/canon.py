"""Writes XML in one strict way, so the same content always gives the same bytes.

One house XML format across all five layers (layer rule 8), and fingerprints that
name the method used. The layer rules are listed at the top of skein/viewport.py.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import hashlib
import xml.etree.ElementTree as ET

from skein.errors import SkeinInputError

HASH_METHOD = "sha256:c14n-v1"


class CanonError(SkeinInputError):
    """Raised when input violates Skein house XML rules."""


def _normalize_eol(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _escape_text(text: str) -> str:
    normalized = _normalize_eol(text)
    return (
        normalized.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _escape_attr(value: str) -> str:
    normalized = _normalize_eol(value)
    return (
        normalized.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace('"', "&quot;")
        .replace("\t", "&#x9;")
        .replace("\n", "&#xA;")
    )


def parse(data: bytes | str) -> ET.Element:
    """Parse house XML bytes (or str) into an Element.

    Rejects XML declarations, processing instructions, comments, DOCTYPE/ENTITY
    declarations, and CDATA sections so the canonical byte form stays minimal,
    deterministic, and safe from entity expansion.
    """
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CanonError(f"invalid UTF-8: {exc}") from exc
    elif isinstance(data, str):
        text = data
    else:
        raise CanonError(f"expected bytes or str, got {type(data).__name__}")

    text = _normalize_eol(text)
    if not text.strip():
        raise CanonError("empty XML input")

    if "<?" in text:
        raise CanonError("XML declarations and processing instructions are forbidden")
    if "<!" in text:
        raise CanonError("DOCTYPE, ENTITY, comments, and CDATA are forbidden")

    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise CanonError(f"malformed XML: {exc}") from exc


def _write_canonical(elem: ET.Element, out: list[str]) -> None:
    tag = elem.tag
    if not isinstance(tag, str) or not tag:
        raise CanonError("element tag must be a non-empty string")

    out.append("<")
    out.append(tag)
    if elem.attrib:
        for key in sorted(elem.attrib):
            out.append(" ")
            out.append(key)
            out.append('="')
            out.append(_escape_attr(str(elem.attrib[key])))
            out.append('"')
    out.append(">")

    if elem.text:
        out.append(_escape_text(elem.text))

    for child in elem:
        _write_canonical(child, out)
        if child.tail:
            out.append(_escape_text(child.tail))

    out.append("</")
    out.append(tag)
    out.append(">")


def canonicalize(elem: ET.Element) -> bytes:
    """Serialize an Element into Skein's exact canonical UTF-8 byte form.

    Guarantees:
    - UTF-8, no XML declaration
    - Attributes sorted lexicographically by key
    - Explicit open/close tags (<tag></tag>, never <tag/>)
    - Standard XML text/attribute escaping; LF-only line endings
    """
    parts: list[str] = []
    _write_canonical(elem, parts)
    return "".join(parts).encode("utf-8")


def region_hash(elem: ET.Element) -> str:
    """Return a method-labelled SHA-256 fingerprint of an element's canonical bytes."""
    digest = hashlib.sha256(canonicalize(elem)).hexdigest()
    return f"{HASH_METHOD}:{digest}"


def make_element(
    tag: str,
    *,
    text: str | None = None,
    attrib: Mapping[str, str] | None = None,
    children: Iterable[ET.Element] = (),
) -> ET.Element:
    """Construct an XML element safely without string interpolation."""
    elem = ET.Element(tag, dict(attrib) if attrib else {})
    if text is not None:
        elem.text = text
    for child in children:
        elem.append(child)
    return elem
