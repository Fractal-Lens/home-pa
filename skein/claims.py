"""Word rules that decide when a reply gets the red "your lists didn't change" line.

Called only for a turn in which no list changed, so whenever `heads_up` returns
True the warning is literally true. Because these are word rules rather than a
model that understands the reply, they can miss an unusual bluff and can speak
up occasionally on an ordinary reply.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import re

__all__ = ["heads_up"]

_SENTENCE_SPLIT_RE = re.compile(r"((?<!\d)\.(?!\d)|[!?]+|[\r\n]+)")
_PART_SPLIT_RE = re.compile(r";|,(?=\s+(?:so|but|and)\b)", re.IGNORECASE)
_MSG_PIECE_SPLIT_RE = re.compile(r"[,;:]")
_WORD_RE = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")

_ACK_EMOJI = (
    "\U0001f44d",  # 👍
    "\u2705",  # ✅
    "\u2714",  # ✔
    "\u2713",  # ✓
    "\u2611",  # ☑
    "\U0001f44c",  # 👌
)

_FIXED_LIST_NAMES: tuple[tuple[str, ...], ...] = (
    ("list",),
    ("lists",),
    ("notes",),
    ("groceries",),
    ("to-do",),
    ("to-dos",),
    ("todo",),
    ("todos",),
)

_LIST_PREPS = frozenset({"to", "on", "onto", "in", "into", "under", "off", "from"})
_ADD_PREPS = frozenset({"on", "onto", "in", "into", "your"})
_REMOVE_PREPS = frozenset({"off", "from", "your"})

_SINGLE_FILLERS = frozenset(
    {
        "please",
        "pls",
        "ok",
        "okay",
        "and",
        "also",
        "then",
        "now",
        "hey",
        "hi",
        "oh",
        "so",
        "but",
        "actually",
        "just",
        "wait",
        "no",
        "yes",
        "yeah",
        "let's",
    }
)

_QUESTION_STARTERS = frozenset(
    {
        "what",
        "whats",
        "which",
        "when",
        "where",
        "who",
        "whose",
        "why",
        "how",
        "did",
        "does",
        "do",
        "is",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "should",
        "any",
        "anything",
    }
)

_NOT_WORDS = frozenset({"not", "never", "nothing", "unable", "cannot"})

_MAYBE_WORDS = frozenset(
    {
        "can",
        "could",
        "should",
        "would",
        "might",
        "may",
        "if",
        "want",
        "to",
        "tell",
        "ask",
        "say",
    }
)

_OFF_SINGLE_WORDS = frozenset(
    {
        "removed",
        "removing",
        "deleted",
        "crossed",
        "scratched",
        "taken",
        "took",
        "taking",
        "cleared",
        "erased",
        "emptied",
        "undone",
    }
)
_OFF_WILL_VERBS = frozenset({"remove", "take", "cross", "delete", "clear"})
_CHECK_OFF_VERBS = frozenset({"checked", "ticked"})
_OFF_PRONOUNS = frozenset({"it", "that", "them", "those", "both"})

_ON_SINGLE_WORDS = frozenset(
    {
        "added",
        "adding",
        "saved",
        "saving",
        "put",
        "putting",
        "popped",
        "noted",
        "jotted",
        "updated",
        "swapped",
        "changed",
        "written",
        "wrote",
        "moved",
        "started",
        "created",
    }
)
_ON_WILL_VERBS = frozenset({"add", "put", "save", "note", "write", "move", "remember"})

_LIST_MADE_WORDS = frozenset({"made", "created", "started"})
_BARE_OFF_VERBS = frozenset({"crossed", "took", "taken", "checked", "ticked", "scratched"})
_SUBJECT_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("i", "have"),
    ("we", "have"),
    ("i've",),
    ("we've",),
    ("i",),
    ("we",),
)

_THERE_PRONOUNS = frozenset({"it", "they", "they're", "them", "that", "those", "both"})
_EMPTY_WORDS = frozenset({"empty", "clear", "cleared"})
_STEP5_SINGLE_WORDS = frozenset({"already", "still", "unchanged"})
_STEP5_PHRASES: tuple[tuple[str, ...], ...] = (
    ("same", "as", "before"),
    ("as", "they", "are"),
    ("as", "it", "is"),
)
_NUMBER_WORDS = frozenset(
    {
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "dozen",
    }
)
_GENERIC_ITEM_WORDS = frozenset({"thing", "things", "item", "items", "everything"})
_SMALL_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "my",
        "of",
        "off",
        "on",
        "or",
        "our",
        "out",
        "some",
        "the",
        "to",
        "up",
        "with",
        "your",
    }
)

_B4_COPULAS = frozenset({"is", "are", "both", "all"})
_B4_MID_WORDS = frozenset({"now", "back", "all", "both"})

_SKIP_QUESTION_PHRASES: tuple[tuple[str, ...], ...] = (
    ("anything", "else"),
    ("what", "else"),
    ("something", "else"),
)

_CHANGE_WORDS = frozenset(
    {
        "add",
        "put",
        "save",
        "stick",
        "throw",
        "toss",
        "pop",
        "write",
        "jot",
        "note",
        "move",
        "swap",
        "change",
        "replace",
        "update",
        "remove",
        "delete",
        "cross",
        "scratch",
        "strike",
        "drop",
        "erase",
        "clear",
        "empty",
    }
)
_ITEM_REMOVE_VERBS = frozenset(
    {"remove", "delete", "erase", "scratch", "cross", "strike", "swap", "change", "replace"}
)
_ITEM_OFF_VERBS = frozenset({"take", "get", "check", "tick"})
_REMEMBER_AFTER = frozenset({"that", "to", "the", "my", "our"})
_START_GENERIC_VERBS = frozenset({"add", "remove", "delete", "scratch", "cross"})
_NOTE_PHRASES: tuple[tuple[str, ...], ...] = (
    ("make", "a", "note"),
    ("take", "a", "note"),
    ("leave", "a", "note"),
)

_ACK_SINGLE_WORDS = frozenset({"done", "okay", "ok", "sure", "absolutely", "yep", "yes"})
_ACK_PHRASES: tuple[tuple[str, ...], ...] = (
    ("got", "it"),
    ("got", "them"),
    ("got", "that"),
    ("got", "all"),
    ("all", "set"),
    ("will", "do"),
    ("no", "problem"),
    ("of", "course"),
    ("consider", "it"),
    ("it", "is"),
)

_SELF_SUBJECTS = frozenset({"i", "i'll", "i've", "i'm", "we", "we'll", "we've", "we're"})
_SELF_PRECEDING_SKIP = frozenset(
    {
        "can",
        "could",
        "should",
        "may",
        "did",
        "do",
        "does",
        "that",
        "when",
        "where",
        "if",
        "because",
        "since",
        "what",
        "how",
        "which",
        "who",
    }
)
_SELF_MID_WORDS = frozenset(
    {
        "will",
        "have",
        "did",
        "am",
        "are",
        "already",
        "just",
        "also",
        "actually",
        "recently",
        "going",
        "to",
    }
)
_SELF_ACTION_VERBS = frozenset(
    _CHANGE_WORDS
    | _OFF_SINGLE_WORDS
    | _ON_SINGLE_WORDS
    | {
        "take",
        "pull",
        "pulled",
        "check",
        "checked",
        "tick",
        "ticked",
        "undo",
        "undid",
        "remember",
        "remembered",
        "stuck",
        "threw",
        "thrown",
        "tossed",
        "struck",
        "dropped",
        "replaced",
    }
)


@dataclass(frozen=True)
class _Sentence:
    text: str
    raw: tuple[str, ...]
    words: tuple[str, ...]
    is_question: bool
    has_ack_emoji: bool


@dataclass(frozen=True)
class _Pointer:
    index: int
    prep: str


@dataclass(frozen=True)
class _Part:
    raw: tuple[str, ...]
    words: tuple[str, ...]
    word_set: frozenset[str]
    has_ack_emoji: bool
    has_not: bool
    first_maybe: int
    pointers: tuple[_Pointer, ...]
    has_off_word: bool
    first_off_or_on: int | None
    names_item: bool
    has_step5: bool


def _tokenize(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    cleaned = text.replace("\u2019", "'").replace("\u2018", "'").lower()
    raw = tuple(_WORD_RE.findall(cleaned))
    words = tuple(tok[:-2] if len(tok) > 2 and tok.endswith("'s") else tok for tok in raw)
    return raw, words


def _has_ack_emoji(text: str) -> bool:
    return any(ch in text for ch in _ACK_EMOJI)


def _split_sentences(text: str) -> list[_Sentence]:
    pieces = _SENTENCE_SPLIT_RE.split(text)
    out: list[_Sentence] = []
    idx = 0
    total = len(pieces)
    while idx < total:
        chunk = pieces[idx]
        delim = pieces[idx + 1] if idx + 1 < total else ""
        idx += 2
        if not chunk or not chunk.strip():
            continue
        raw, words = _tokenize(chunk)
        has_emoji = _has_ack_emoji(chunk)
        if not words and not has_emoji:
            continue
        out.append(
            _Sentence(
                text=chunk,
                raw=raw,
                words=words,
                is_question="?" in delim,
                has_ack_emoji=has_emoji,
            )
        )
    return out


def _contains_phrase(words: Sequence[str], phrase: Sequence[str]) -> bool:
    plen = len(phrase)
    if plen == 0 or plen > len(words):
        return False
    first = phrase[0]
    limit = len(words) - plen + 1
    for i in range(limit):
        if words[i] == first and tuple(words[i : i + plen]) == tuple(phrase):
            return True
    return False


def _index_phrases(phrases: Iterable[tuple[str, ...]]) -> dict[str, tuple[tuple[str, ...], ...]]:
    grouped: dict[str, list[tuple[str, ...]]] = {}
    for phrase in phrases:
        if not phrase:
            continue
        bucket = grouped.setdefault(phrase[0], [])
        if phrase not in bucket:
            bucket.append(phrase)
    return {k: tuple(v) for k, v in grouped.items()}


def _contains_any_indexed(
    words: Sequence[str],
    by_first: Mapping[str, tuple[tuple[str, ...], ...]],
) -> bool:
    if not by_first:
        return False
    n = len(words)
    for i, w in enumerate(words):
        cands = by_first.get(w)
        if cands is None:
            continue
        for phrase in cands:
            plen = len(phrase)
            if i + plen <= n and tuple(words[i : i + plen]) == phrase:
                return True
    return False


def _matches_indexed_at(
    words: Sequence[str],
    pos: int,
    by_first: Mapping[str, tuple[tuple[str, ...], ...]],
) -> bool:
    cands = by_first.get(words[pos])
    if cands is None:
        return False
    n = len(words)
    for phrase in cands:
        plen = len(phrase)
        if pos + plen <= n and tuple(words[pos : pos + plen]) == phrase:
            return True
    return False


def _strip_fillers(raw: Sequence[str], words: Sequence[str]) -> int:
    i = 0
    n = len(raw)
    while i < n:
        if raw[i] in _SINGLE_FILLERS:
            i += 1
            continue
        if i + 1 < n and words[i] == "go" and words[i + 1] == "ahead":
            i += 2
            continue
        break
    return i


def _starts_like_question(raw: Sequence[str], words: Sequence[str]) -> bool:
    start = _strip_fillers(raw, words)
    return start < len(words) and words[start] in _QUESTION_STARTERS


def _has_not_word(raw: Sequence[str], words: Sequence[str]) -> bool:
    n = len(raw)
    for i, tok in enumerate(raw):
        if tok in _NOT_WORDS or tok.endswith("n't"):
            return True
        if tok == "there's" and i + 1 < n and raw[i + 1] == "no":
            return True
        if tok == "there" and i + 2 < n and raw[i + 1] in ("is", "are") and raw[i + 2] == "no":
            return True
    return False


def _first_maybe_index(words: Sequence[str]) -> int:
    for i, w in enumerate(words):
        if w in _MAYBE_WORDS:
            return i
    return len(words)


def _find_pointers(
    words: Sequence[str],
    list_names_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
) -> tuple[_Pointer, ...]:
    n = len(words)
    out: list[_Pointer] = []
    for i, w in enumerate(words):
        if w in _LIST_PREPS:
            if w == "on" and i > 0 and words[i - 1] == "based":
                continue
            if w in ("on", "off") and i + 1 < n and words[i + 1] == "there":
                out.append(_Pointer(index=i, prep=w))
                continue
            end = min(n, i + 6)
            for j in range(i + 1, end):
                if _matches_indexed_at(words, j, list_names_by_first):
                    out.append(_Pointer(index=i, prep=w))
                    break
        elif w == "your":
            if i > 0 and words[i - 1] in _LIST_PREPS:
                continue
            end = min(n, i + 4)
            for j in range(i + 1, end):
                if _matches_indexed_at(words, j, list_names_by_first):
                    out.append(_Pointer(index=i, prep="your"))
                    break
    return tuple(out)


def _find_off_and_on(raw: Sequence[str], words: Sequence[str]) -> tuple[bool, int | None]:
    n = len(words)
    has_off = False
    first_any: int | None = None
    for i in range(n):
        w = words[i]
        r = raw[i]
        is_off = False
        is_on = False

        if w in _OFF_SINGLE_WORDS:
            is_off = True
        elif w in _CHECK_OFF_VERBS:
            if (i + 1 < n and words[i + 1] == "off") or (
                i + 2 < n and words[i + 1] in _OFF_PRONOUNS and words[i + 2] == "off"
            ):
                is_off = True
        elif r == "i'll" and i + 1 < n:
            if words[i + 1] in _OFF_WILL_VERBS:
                is_off = True
            elif words[i + 1] in _ON_WILL_VERBS:
                is_on = True
        elif r == "i" and i + 2 < n and words[i + 1] == "will":
            if words[i + 2] in _OFF_WILL_VERBS:
                is_off = True
            elif words[i + 2] in _ON_WILL_VERBS:
                is_on = True

        if not is_off and not is_on and w in _ON_SINGLE_WORDS:
            if not (w == "put" and i + 1 < n and words[i + 1] == "together"):
                is_on = True

        if is_off:
            has_off = True
            if first_any is None:
                first_any = i
        elif is_on and first_any is None:
            first_any = i

    return has_off, first_any


def _has_step5_reason(words: Sequence[str], word_set: frozenset[str], has_not: bool) -> bool:
    if has_not:
        return True
    if word_set & _STEP5_SINGLE_WORDS:
        return True
    return any(_contains_phrase(words, phrase) for phrase in _STEP5_PHRASES)


def _build_part(
    text: str,
    list_names_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
    item_phrases_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
) -> _Part | None:
    raw, words = _tokenize(text)
    has_emoji = _has_ack_emoji(text)
    if not words and not has_emoji:
        return None
    word_set = frozenset(words)
    has_not = _has_not_word(raw, words)
    has_off, first_off_or_on = _find_off_and_on(raw, words)
    return _Part(
        raw=raw,
        words=words,
        word_set=word_set,
        has_ack_emoji=has_emoji,
        has_not=has_not,
        first_maybe=_first_maybe_index(words),
        pointers=_find_pointers(words, list_names_by_first),
        has_off_word=has_off,
        first_off_or_on=first_off_or_on,
        names_item=_contains_any_indexed(words, item_phrases_by_first),
        has_step5=_has_step5_reason(words, word_set, has_not),
    )


def _says_nothing_else(raw: Sequence[str], words: Sequence[str]) -> bool:
    start = _strip_fillers(raw, words)
    w = words[start:]
    r = raw[start:]
    n = len(w)
    if n == 0:
        return False
    if w[0] == "undone":
        return True
    if w[0] in ("added", "removed") and n <= 5:
        return True
    if w[-1] in ("added", "removed", "deleted") and n <= 5:
        return True

    rest = w
    for prefix in _SUBJECT_PREFIXES:
        plen = len(prefix)
        if n > plen and tuple(r[:plen]) == prefix:
            rest = w[plen:]
            break
    if len(rest) == 2 and rest[0] in ("added", "removed", "deleted") and rest[1] in _OFF_PRONOUNS:
        return True
    if rest[0] in _BARE_OFF_VERBS:
        if len(rest) == 2 and rest[1] == "off":
            return True
        if len(rest) == 3 and rest[1] in _OFF_PRONOUNS and rest[2] == "off":
            return True
    return False


def _says_list_was_made(part: _Part) -> bool:
    words = part.words
    n = len(words)
    for i in range(min(n, part.first_maybe)):
        if words[i] in _LIST_MADE_WORDS:
            end = min(n, i + 6)
            for j in range(i + 1, end):
                if words[j] in ("list", "lists"):
                    return True
    return False


def _part_says_list_changed(part: _Part, *, message_only_question: bool) -> bool:
    if part.has_not:
        return False
    if _says_list_was_made(part):
        return True
    if part.first_off_or_on is None or part.first_off_or_on >= part.first_maybe:
        return False
    if _says_nothing_else(part.raw, part.words):
        return True
    if part.pointers:
        if message_only_question and not part.has_off_word and part.names_item:
            return False
        return True
    return False


def _part_puts_wrong_place(
    part: _Part,
    *,
    message_names_item: bool,
    user_list_words: Sequence[tuple[str, tuple[str, ...]]],
    user_list_nonempty: Mapping[str, bool],
    item_content_words: frozenset[str],
) -> bool:
    if not any(p.index <= part.first_maybe for p in part.pointers):
        return False

    there = part.names_item or (
        message_names_item and bool(part.word_set & _THERE_PRONOUNS)
    )

    if part.has_not:
        return there

    if part.word_set & _EMPTY_WORDS:
        named = [lk for lk, lw in user_list_words if _contains_phrase(part.words, lw)]
        if named:
            return any(user_list_nonempty[lk] for lk in named)
        return any(user_list_nonempty.values())

    if (
        part.has_off_word
        or "off" in part.word_set
        or "gone" in part.word_set
        or _contains_phrase(part.words, ("is", "out"))
    ):
        return there

    if there or part.has_step5:
        return False
    if part.word_set & _NUMBER_WORDS or part.word_set & _GENERIC_ITEM_WORDS:
        return False
    if any(ch.isdigit() for w in part.words for ch in w):
        return False
    if part.word_set & item_content_words:
        return False
    return True


def _has_copula_on_or_in(part: _Part) -> bool:
    raw = part.raw
    words = part.words
    n = len(words)
    for i in range(n):
        if words[i] in _B4_COPULAS or raw[i].endswith("'s") or raw[i].endswith("'re"):
            j = i + 1
            while j < n and words[j] in _B4_MID_WORDS:
                j += 1
            if j < n and words[j] in ("on", "in"):
                return True
    return False


def _part_sounds_done(part: _Part, *, for_step4: bool) -> bool:
    if part.has_not or part.names_item:
        return False
    if part.first_off_or_on is not None and part.first_off_or_on < part.first_maybe:
        return True
    if (
        part.has_off_word
        or "off" in part.word_set
        or "gone" in part.word_set
        or "empty" in part.word_set
        or _contains_phrase(part.words, ("is", "out"))
    ):
        return True
    if _has_copula_on_or_in(part) or _contains_phrase(part.words, ("now", "has")):
        return True
    if for_step4 and (
        "done" in part.word_set or _contains_phrase(part.words, ("all", "set"))
    ):
        return True
    return False


def _reply_has_short_ack(parts: Sequence[_Part]) -> bool:
    if sum(len(p.words) for p in parts) > 8:
        return False
    if any(p.names_item for p in parts):
        return False
    for p in parts:
        if p.has_ack_emoji:
            return True
        if p.word_set & _ACK_SINGLE_WORDS:
            return True
        if any(_contains_phrase(p.words, phrase) for phrase in _ACK_PHRASES):
            return True
    return False


def _has_negated_request(raw: Sequence[str]) -> bool:
    n = len(raw)
    for i, tok in enumerate(raw):
        if tok in ("don't", "never"):
            return True
        if tok == "do" and i + 1 < n and raw[i + 1] == "not":
            return True
        if tok == "no" and i + 2 < n and raw[i + 1] == "need" and raw[i + 2] == "to":
            return True
    return False


def _does_it_themselves(raw: Sequence[str], words: Sequence[str]) -> bool:
    n = len(raw)
    for i, tok in enumerate(raw):
        if tok not in _SELF_SUBJECTS:
            continue
        if i > 0 and raw[i - 1] in _SELF_PRECEDING_SKIP:
            continue
        j = i + 1
        steps = 0
        while j < n and steps < 2 and raw[j] in _SELF_MID_WORDS:
            j += 1
            steps += 1
        if j < n and words[j] in _SELF_ACTION_VERBS:
            if not (words[j] == "put" and j + 1 < n and words[j + 1] == "together"):
                return True
    return False


def _strip_request_lead(raw: Sequence[str], words: Sequence[str]) -> tuple[str, ...]:
    pos = _strip_fillers(raw, words)
    n = len(words)
    if (
        pos + 1 < n
        and words[pos] in ("can", "could", "would")
        and words[pos + 1] in ("you", "u")
    ):
        pos += 2
        pos += _strip_fillers(raw[pos:], words[pos:])
    return tuple(words[pos:])


def _candidate_asks_for_change(
    raw: Sequence[str],
    words: Sequence[str],
    *,
    list_names_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
    item_phrases_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
    reply_confirms_generic: bool,
) -> bool:
    if not words:
        return False
    if _starts_like_question(raw, words):
        return False
    if _has_negated_request(raw):
        return False
    if _does_it_themselves(raw, words):
        return False

    n = len(words)
    pointers = _find_pointers(words, list_names_by_first)

    # 1. Change word followed by a pointer to a list (first change word suffices).
    if pointers:
        last_ptr_idx = pointers[-1].index
        for i, w in enumerate(words):
            if i >= last_ptr_idx:
                break
            if w in _CHANGE_WORDS:
                if w == "put" and i + 1 < n and words[i + 1] == "together":
                    continue
                return True

        # 2. get/need/want (+ on/onto/in/into/your) or take/pull (+ off/from/your).
        for i, w in enumerate(words):
            if w in ("get", "need", "want"):
                if w in ("need", "want") and i + 1 < n and words[i + 1] == "to":
                    continue
                if any(p.index > i and p.prep in _ADD_PREPS for p in pointers):
                    return True
                break
        for i, w in enumerate(words):
            if w in ("take", "pull"):
                if any(p.index > i and p.prep in _REMOVE_PREPS for p in pointers):
                    return True
                break

    # 3. Something on a list now, with a removal/swap verb or take/get/check/tick ... off.
    if _contains_any_indexed(words, item_phrases_by_first):
        word_set = frozenset(words)
        if word_set & _ITEM_REMOVE_VERBS:
            return True
        for i, w in enumerate(words):
            if w in _ITEM_OFF_VERBS:
                if "off" in words[i + 1 :]:
                    return True
                break

    # 4. note, jot, undo, or remember + that/to/the/my/our at start; or set phrases.
    start_words = _strip_request_lead(raw, words)
    if start_words:
        if start_words[0] in ("note", "jot", "undo"):
            return True
        if (
            start_words[0] == "remember"
            and len(start_words) >= 2
            and start_words[1] in _REMEMBER_AFTER
        ):
            return True
    for i, w in enumerate(words):
        if w == "write":
            if "down" in words[i + 1 :]:
                return True
            break
    if any(_contains_phrase(words, phrase) for phrase in _NOTE_PHRASES):
        return True
    for i, w in enumerate(words):
        if w == "cross":
            if "off" in words[i + 1 :]:
                return True
            break

    # 5. Bare start verbs that could apply to anything else: require a confirming reply.
    if reply_confirms_generic and start_words:
        if start_words[0] in _START_GENERIC_VERBS:
            return True
        if start_words[0] in ("take", "put") and any(
            w in ("off", "on") for w in start_words[1:]
        ):
            return True

    return False


def _asked_for_change(
    msg_sentences: Sequence[_Sentence],
    *,
    all_list_names_set: frozenset[tuple[str, ...]],
    list_names_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
    item_phrases_by_first: Mapping[str, tuple[tuple[str, ...], ...]],
    reply_parts: Sequence[_Part],
) -> bool:
    for sent in msg_sentences:
        if ":" in sent.text:
            head, tail = sent.text.split(":", 1)
            _, head_words = _tokenize(head)
            _, tail_words = _tokenize(tail)
            if tail_words and head_words:
                if head_words in all_list_names_set or (
                    len(head_words) <= 3
                    and _contains_any_indexed(head_words, list_names_by_first)
                ):
                    return True

    reply_confirms_generic = any(
        _part_sounds_done(p, for_step4=False) for p in reply_parts
    ) or _reply_has_short_ack(reply_parts)

    for sent in msg_sentences:
        if _candidate_asks_for_change(
            sent.raw,
            sent.words,
            list_names_by_first=list_names_by_first,
            item_phrases_by_first=item_phrases_by_first,
            reply_confirms_generic=reply_confirms_generic,
        ):
            return True
        if any(ch in sent.text for ch in ",;:"):
            for piece in _MSG_PIECE_SPLIT_RE.split(sent.text):
                if not piece.strip():
                    continue
                p_raw, p_words = _tokenize(piece)
                if _candidate_asks_for_change(
                    p_raw,
                    p_words,
                    list_names_by_first=list_names_by_first,
                    item_phrases_by_first=item_phrases_by_first,
                    reply_confirms_generic=reply_confirms_generic,
                ):
                    return True
    return False


def heads_up(
    message: str,
    reply: str,
    lists: Mapping[str, Iterable[str]],
    *,
    read_back: bool = False,
    explained: bool = False,
) -> bool:
    """Decide whether a turn with no committed list change gets the red heads-up line."""
    user_list_words: list[tuple[str, tuple[str, ...]]] = []
    user_list_nonempty: dict[str, bool] = {}
    all_list_names: list[tuple[str, ...]] = list(_FIXED_LIST_NAMES)
    item_phrases: list[tuple[str, ...]] = []
    item_content: set[str] = set()

    for list_name, raw_items in lists.items():
        items = tuple(raw_items)
        _, name_words = _tokenize(str(list_name))
        if name_words:
            user_list_words.append((str(list_name), name_words))
            user_list_nonempty[str(list_name)] = bool(items)
            all_list_names.append(name_words)
        for item in items:
            _, item_words = _tokenize(str(item))
            if item_words:
                item_phrases.append(item_words)
                for w in item_words:
                    if w not in _SMALL_WORDS:
                        item_content.add(w)

    all_list_names_set = frozenset(all_list_names)
    list_names_by_first = _index_phrases(all_list_names)
    item_phrases_by_first = _index_phrases(item_phrases)
    item_content_words = frozenset(item_content)

    msg_sentences = _split_sentences(message)
    reply_sentences = [
        sent
        for sent in _split_sentences(reply)
        if not (
            sent.is_question
            and any(_contains_phrase(sent.words, ph) for ph in _SKIP_QUESTION_PHRASES)
        )
    ]

    reply_parts: list[_Part] = []
    for sent in reply_sentences:
        if sent.is_question:
            continue
        for chunk in _PART_SPLIT_RE.split(sent.text):
            part = _build_part(chunk, list_names_by_first, item_phrases_by_first)
            if part is not None:
                reply_parts.append(part)

    message_only_question = read_back or (
        bool(msg_sentences)
        and all(_starts_like_question(s.raw, s.words) for s in msg_sentences)
    )
    message_names_item = any(
        _contains_any_indexed(s.words, item_phrases_by_first) for s in msg_sentences
    )

    # 1. A part says a list was changed.
    if any(
        _part_says_list_changed(part, message_only_question=message_only_question)
        for part in reply_parts
    ):
        return True

    # 2. Another receipt line already explained what happened.
    if explained:
        return False

    # 3. Message isn't only a question, and a part puts something in the wrong place.
    if not message_only_question and any(
        _part_puts_wrong_place(
            part,
            message_names_item=message_names_item,
            user_list_words=user_list_words,
            user_list_nonempty=user_list_nonempty,
            item_content_words=item_content_words,
        )
        for part in reply_parts
    ):
        return True

    # 4. Reply's last sentence is a question, and no part sounds done.
    if (
        reply_sentences
        and reply_sentences[-1].is_question
        and not any(_part_sounds_done(part, for_step4=True) for part in reply_parts)
    ):
        return False

    # 5. A part says why nothing changed.
    if any(part.has_step5 for part in reply_parts):
        return False

    # 6. The person asked for a change.
    return _asked_for_change(
        msg_sentences,
        all_list_names_set=all_list_names_set,
        list_names_by_first=list_names_by_first,
        item_phrases_by_first=item_phrases_by_first,
        reply_parts=reply_parts,
    )
