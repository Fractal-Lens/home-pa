"""The private-name guard (Promise P49, ADR-035).

The maintainer's private details must never be in this repo, in any version of any file.
The list of them can't live here either, so the guard reads it from outside the repo:

- `PRIVATE_NAMES_FILE` is the path of a text file with one entry per line.
- `PRIVATE_NAMES` is the same text itself, for a secret in CI.

Blank lines and lines starting with `#` are skipped. A name typed with its accents is found
without them too, but not the other way round. With neither setting there's nothing to check
against, so the test skips. That's normal for everyone but the maintainer.

The guard never prints an entry, only which line of the list it's on. With `PRIVATE_NAMES`
it doesn't say where it found one either, because anyone can read a public repo's CI logs.
It can't see inside packed files such as a zip or a PDF, or inside base64.

To check any clone by hand:

    python tests/private_names.py [folder]
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
import functools
import html
import io
import itertools
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote
from zoneinfo import available_timezones

LIST_FILE_ENV = "PRIVATE_NAMES_FILE"
LIST_TEXT_ENV = "PRIVATE_NAMES"
MIN_ENTRY_LETTERS = 3
MAX_SHOWN = 40

# An entry has to stand on its own: `Ann` isn't in `Hannah`. A digit, an underscore or the
# capital of a new word ends a name too, so it is in `ann2`, `ann_list`, `annList` and
# `HTTPAnn`. One `s` may follow it.
_LETTER = "[A-Za-zÀ-ÖØ-öø-ɏ]"
_CAPITAL = "(?:(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z]))"
_BEFORE_LETTER = rf"(?:(?<!{_LETTER})|{_CAPITAL})"
_AFTER_LETTER = rf"(?=[sS]?(?:(?!{_LETTER})|{_CAPITAL}))"

# A character can be written as a code: %20 in a link, \n or \u00e9 in source code, and
# &nbsp; or &#233; on a web page.
_CODE = re.compile(
    r"%[0-9A-Fa-f]{2}(?:%[0-9A-Fa-f]{2})*"
    r"|\\\\*(?:[nrt]|x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4})"
    r"|&#?\w+;"
)

# IDs and signatures are random letters, so a short name can turn up in one by chance, and
# GitHub signs every merge made on its site. Only a signature's long lines are left out.
# Its other lines, such as a Comment, are searched.
_ID = re.compile(rb"^(?:tree|parent|object) [0-9a-f]{40,}$", re.MULTILINE)
_SIGNATURE = re.compile(rb"-{5}BEGIN \w+ SIGNATURE-{5}.*?-{5}END \w+ SIGNATURE-{5}", re.DOTALL)
_SIGNATURE_LINE = re.compile(rb"^ ?[A-Za-z0-9+/]{40,}=*$", re.MULTILINE)


class PrivateNamesError(Exception):
    """The list or the repo couldn't be read. The message never holds an entry."""


@dataclass(frozen=True)
class Entry:
    """One line of the private list. Its text stays out of the repr."""

    number: int
    text: str = field(repr=False)

    @functools.cached_property
    def pattern(self) -> re.Pattern[str]:
        """Match the entry in any case, with any punctuation or line break between its words."""
        words = re.findall(r"[^\W_]+", self.text)
        body = "".join(map(_spellings, words[0]))
        for left, right in itertools.pairwise(words):
            # Two numbers need something between them, or `10.1` would be in `101`.
            gap = r"[\W_]+" if left[-1].isdigit() and right[0].isdigit() else r"[\W_]*"
            body += gap + "".join(map(_spellings, right))
        before = r"(?<!\d)" if words[0][0].isdigit() else _BEFORE_LETTER
        after = r"(?!\d)" if words[-1][-1].isdigit() else _AFTER_LETTER
        return re.compile(f"{before}(?i:{body}){after}")

    @functools.cached_property
    def hint(self) -> str:
        """The entry's longest plain piece. A text without it can't hold the entry."""
        return max(re.split("[^a-z0-9]+", self.text.casefold()), key=len)


@dataclass(frozen=True)
class Finding:
    """One place that holds an entry."""

    place: str
    entry_number: int


@dataclass(frozen=True)
class Report:
    """What was checked, and what was found."""

    entries: int
    checked: Mapping[str, int]
    findings: tuple[Finding, ...]

    @property
    def summary(self) -> str:
        """The counts alone, which are safe to show anyone."""
        checked = ", ".join(f"{kind}: {count}" for kind, count in self.checked.items())
        result = f"Found {len(self.findings)}." if self.findings else "Clean: none of them is here."
        return f"Checked for {self.entries} private entries ({checked}).\n{result}"

    def __str__(self) -> str:
        places = [f"- {found.place}: line {found.entry_number} of the list" for found in self.findings]
        if len(places) > MAX_SHOWN:
            places[MAX_SHOWN:] = [f"- and {len(places) - MAX_SHOWN} more"]
        return "\n".join([self.summary, *places])


def _spellings(letter: str) -> str:
    """Match a letter. One with an accent also matches in two characters, or without it."""
    apart = unicodedata.normalize("NFD", letter)
    return letter if len(apart) == 1 else f"(?:{letter}|{apart}|{apart[0]})"


def parse_entries(text: str) -> tuple[Entry, ...]:
    """Read the list. Each entry keeps its line number, so it can be found without its text."""
    entries: list[Entry] = []
    for number, line in enumerate(text.removeprefix("\ufeff").splitlines(), start=1):
        line = unicodedata.normalize("NFC", line.strip())
        if not line or line.startswith("#"):
            continue
        if sum(map(str.isalnum, line)) < MIN_ENTRY_LETTERS:
            raise PrivateNamesError(
                f"Line {number} of the private list is too short to search for. "
                f"An entry needs at least {MIN_ENTRY_LETTERS} letters or digits."
            )
        entries.append(Entry(number, line))
    if not entries:
        raise PrivateNamesError("The private list has no entries.")
    return tuple(entries)


def load_entries() -> tuple[Entry, ...] | None:
    """Return the list, or None when neither setting is there. A broken list is an error."""
    list_file = os.environ.get(LIST_FILE_ENV, "").strip()
    if list_file:
        try:
            return parse_entries(Path(list_file).expanduser().read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            reason = type(exc).__name__
            raise PrivateNamesError(f"The file in {LIST_FILE_ENV} can't be read ({reason}).") from None
    list_text = os.environ.get(LIST_TEXT_ENV, "")
    return parse_entries(list_text) if list_text.strip() else None


@functools.cache
def _zone_ids() -> re.Pattern[str]:
    zones = sorted((zone for zone in available_timezones() if "/" in zone), key=len, reverse=True)
    names = "|".join(re.escape(zone).replace("/", "(?:/|%2[Ff])") for zone in zones)
    return re.compile(rf"(?<!\w)(?:{names})(?!\w)")


def in_zone_id(text: str, match: re.Match[str]) -> bool:
    """True when the match is part of an IANA time-zone ID such as `America/Denver`."""
    nearby = _zone_ids().finditer(text, max(0, match.start() - 64), match.end() + 64)
    return any(zone.start() <= match.start() and match.end() <= zone.end() for zone in nearby)


def _decoded(code: re.Match[str]) -> str:
    """Return the characters that a code stands for. A line break becomes a space."""
    written = code[0]
    if written[0] == "%":
        plain = unquote(written)
    elif written[0] == "&":
        plain = html.unescape(written)
    else:
        number = written.lstrip("\\")[1:]
        plain = chr(int(number, 16)) if number else " "
    return plain.replace("\n", " ")


def find_in_text(text: str, entries: Sequence[Entry]) -> Iterator[tuple[int, Entry]]:
    """Yield `(line number, entry)` for every entry that `text` holds, plainly or in codes."""
    versions = [text]
    while (plainer := _CODE.sub(_decoded, versions[-1])) != versions[-1]:
        versions.append(plainer)  # a code can stand for a code: %252F is %2F, which is /

    found: dict[tuple[int, Entry], None] = {}  # a dict keeps them in order, each one once
    for version in versions:
        folded = version.casefold()
        for entry in entries:
            if entry.hint not in folded:
                continue  # a quick no, so the slower search runs on few texts
            for match in entry.pattern.finditer(version):
                if not in_zone_id(version, match):
                    found[version.count("\n", 0, match.start()) + 1, entry] = None
    yield from found


def is_text(data: bytes) -> bool:
    """True for ordinary text, which is UTF-8 without a zero byte."""
    try:
        return "\x00" not in data.decode("utf-8")
    except UnicodeDecodeError:
        return False


def readings(data: bytes) -> Iterator[str]:
    """Yield every way to read some bytes as text. Ordinary text has only one."""
    yield data.decode("utf-8", errors="replace")
    if not is_text(data):
        yield data.decode("cp1252", errors="replace")  # older Windows programs
        for start in (0, 1):  # PowerShell's `>` and photo details use UTF-16
            yield data[start:].decode("utf-16-le", errors="replace")
            yield data[start:].decode("utf-16-be", errors="replace")


def find_in_bytes(data: bytes, entries: Sequence[Entry]) -> Iterator[tuple[int, Entry]]:
    """Yield the same for bytes, in every way that they can be read."""
    for text in readings(data):
        yield from find_in_text(text, entries)


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    command = ["git", "--no-replace-objects", *args]
    try:
        done = subprocess.run(command, cwd=root, input=stdin, capture_output=True)
    except OSError as exc:
        raise PrivateNamesError(f"git couldn't start in that folder ({type(exc).__name__}).") from None
    if done.returncode != 0:
        # git's own words can name a home folder, so they aren't passed on.
        raise PrivateNamesError(f"git {args[0]} failed there, with exit code {done.returncode}.")
    return done.stdout


def _read_objects(root: Path, ids: Sequence[str]) -> Iterator[tuple[str, str, bytes]]:
    """Yield `(id, kind, content)` for each git object."""
    raw = _git(root, "cat-file", "--batch", stdin="\n".join([*ids, ""]).encode("ascii"))
    at = 0
    for object_id in ids:
        header_end = raw.index(b"\n", at)
        header = raw[at:header_end].decode("ascii").split(" ")
        if len(header) != 3:
            raise PrivateNamesError(f"git can't read object {object_id[:9]}, so the check isn't complete.")
        start, size = header_end + 1, int(header[2])
        yield object_id, header[1], raw[start : start + size]
        at = start + size + 1


def _without_random_letters(content: bytes) -> bytes:
    """Leave the IDs and the signature out of a commit or tag."""
    return _SIGNATURE.sub(lambda block: _SIGNATURE_LINE.sub(b"", block[0]), _ID.sub(b"", content))


def _read_tree(content: bytes, id_size: int) -> Iterator[tuple[bytes, str]]:
    """Yield `(name, ID)` for each row of a git tree: `mode name`, a zero byte and an ID."""
    at = 0
    while at < len(content):
        name_end = content.index(b"\x00", at)
        name = content[at:name_end].split(b" ", 1)[1]
        at = name_end + 1 + id_size
        yield name, content[name_end + 1 : at].hex()


def _all_paths(trees: Mapping[str, Sequence[tuple[bytes, str]]]) -> list[bytes]:
    """Return every path that any of these trees holds, its folders included."""

    @functools.cache
    def inside(tree: str) -> frozenset[bytes]:
        paths: set[bytes] = set()
        for name, child in trees[tree]:
            paths.add(name)
            if child in trees:
                paths.update(name + b"/" + path for path in inside(child))
        return frozenset(paths)

    return sorted(frozenset().union(*map(inside, trees)))


def scan_repo(root: Path, entries: Sequence[Entry]) -> Report:
    """Check everything a push could publish: files, old versions, names, commits and tags."""
    if _git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise PrivateNamesError("This clone holds only part of the history. Run git fetch --unshallow.")

    found: dict[Finding, None] = {}
    checked = dict.fromkeys(("files", "file versions", "commits", "tag messages"), 0)

    def look(place: str, data: bytes, *, show_line: bool = False) -> None:
        for line, entry in find_in_bytes(data, entries):
            found[Finding(f"{place}, line {line}" if show_line else place, entry.number)] = None

    def shown(path: bytes) -> str:
        if any(find_in_bytes(path, entries)):
            return "a file with an entry in its name"
        return path.decode("utf-8", errors="replace")

    for path in filter(None, _git(root, "ls-files", "-z").split(b"\x00")):
        checked["files"] += 1
        look("the name of a tracked file", path)
        file = root / os.fsdecode(path)
        if file.is_file():
            try:
                data = file.read_bytes()
            except OSError as exc:
                raise PrivateNamesError(f"{shown(path)} can't be read ({type(exc).__name__}).") from None
            look(shown(path), data, show_line=is_text(data))

    listed = _git(root, "rev-list", "--objects", "--all", "--indexed-objects")
    rows = (row.partition(b" ") for row in listed.split(b"\n") if row)
    paths = {object_id.decode("ascii"): path for object_id, _, path in rows}
    trees: dict[str, list[tuple[bytes, str]]] = {}
    for object_id, kind, content in _read_objects(root, list(paths)):
        if kind == "tree":
            trees[object_id] = list(_read_tree(content, len(object_id) // 2))
        elif kind == "blob":
            checked["file versions"] += 1
            place = f"{shown(paths[object_id])} in version {object_id[:9]}"
            look(place, content, show_line=is_text(content))
        else:
            checked["commits" if kind == "commit" else "tag messages"] += 1
            place = f"{kind} {object_id[:9]}, in its message or its names"
            look(place, _without_random_letters(content))
    for path in _all_paths(trees):
        look("a file name in the history", path)
    for name in _git(root, "for-each-ref", "--format=%(refname)").splitlines():
        look("the name of a branch or tag", name)
    return Report(len(entries), checked, tuple(found))


def main(argv: Sequence[str]) -> int:
    """Return 0 when the repo is clean, 1 when it isn't, and 2 when it couldn't be checked."""
    root = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    try:
        entries = load_entries()
        if entries is None:
            raise PrivateNamesError(f"There's no list to check against. Put its path in {LIST_FILE_ENV}.")
        report = scan_repo(root, entries)
    except PrivateNamesError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # its own words, or a traceback, could name a home folder
        print(f"Error: the check broke off ({type(exc).__name__}).", file=sys.stderr)
        return 2
    print(report if os.environ.get(LIST_FILE_ENV, "").strip() else report.summary)
    return 1 if report.findings else 0


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")  # a file name can hold any letter
    raise SystemExit(main(sys.argv[1:]))
