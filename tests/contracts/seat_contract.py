"""The seat contract: what any `NarratorSeat` must do (Promise P50, ADR-036).

`NarratorSeat` in `skein/engine.py` lists one method, `narrate(viewport)`. A seat with only
that can chat, but it gets no lists, weather or other tools. So a model connector needs all
of this:

- `narrate_with_tools(viewport, tool_registry)` returns the reply as plain text, and runs
  tools only through that registry. `narrate(viewport)` does the same without tools.
- The rulebook asks the model to put its reply inside `<emission>` tags. The seat takes
  them off, with `extract_emission` from `adapters/openai_seat.py` and
  `strip_stray_reply_tags` from `skein/ingress.py`.
- `last_error` is None after a reply that worked. When the reply is "", it says what went
  wrong, in words the person can read.
- `last_usage` holds what the last turn used: `model`, `service_tier`, `input_tokens`,
  `cached_tokens`, `cache_write_tokens`, `output_tokens` and `tool_calls`. The engine puts
  it in the record, and `usage_report.py` adds it up.
- `model` is the model's name, which `skein: diagnostic` shows.
- `for_turn()` returns a copy of the seat for one turn, so two people's turns can run side by
  side and neither sees the other's `last_usage` or `last_error`. `copy.copy(self)` is enough
  when a seat keeps nothing else that a turn changes.

If a seat has `max_output_tokens`, the app raises it when someone asks for one long reply.

No rule here calls a real model. A connector's test gives a function that builds the seat
around `provider`, a stand-in for the model's own service. For every call the seat makes,
that function hands `provider` a `Request`, and turns the step it gets back into whatever
the real service would have sent: a reply, a tool call, a cut-off reply or an error.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
import itertools
from pathlib import Path
from typing import Any

from skein import SkeinEngine, SQLiteLedger, load_cartridge
from skein.tools.registry import ToolRegistry, ToolSpec, build_default_tool_registry
from skein.viewport import Viewport


@dataclass(frozen=True)
class Call:
    """One tool the model asks for."""

    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Say:
    """The model answers with this text."""

    text: str
    tokens_in: int = 100
    tokens_out: int = 20


@dataclass(frozen=True)
class Refuse:
    """The model declines, in these words. Many services send this like any other reply."""

    text: str


@dataclass(frozen=True)
class UseTools:
    """The model asks for one or more tools before it answers."""

    calls: tuple[Call, ...]
    tokens_in: int = 100
    tokens_out: int = 20


@dataclass(frozen=True)
class CutOff:
    """The reply hits its length limit, with this text written and maybe a tool call begun."""

    text: str
    calls: tuple[Call, ...] = ()


@dataclass(frozen=True)
class Down:
    """The service can't be reached."""


@dataclass(frozen=True)
class TimesOut:
    """The service takes too long to answer."""


Step = Say | Refuse | UseTools | CutOff | Down | TimesOut


@dataclass(frozen=True)
class Request:
    """What one call sent: all its text, in order, and the names of the tools on offer."""

    text: str
    tools: tuple[str, ...] = ()


class TooManyCalls(BaseException):
    """Stops a seat that never stops by itself. `except Exception` can't swallow it."""


class Provider:
    """A stand-in for the model's service. It plays its steps in order and keeps each request."""

    LIMIT = 25

    def __init__(self, *steps: Step, then: Step = Say("(the script ran out)")) -> None:
        self._steps = itertools.chain(steps, itertools.repeat(then))
        self.requests: list[Request] = []

    def __call__(self, request: Request) -> Step:
        self.requests.append(request)
        if len(self.requests) > self.LIMIT:
            raise TooManyCalls(f"the seat made more than {self.LIMIT} calls for one message")
        return next(self._steps)


MakeSeat = Callable[[Provider], Any]
Rule = Callable[[MakeSeat], None]

RULES: dict[str, Rule] = {}

CARTRIDGE = Path(__file__).resolve().parents[2] / "cartridges" / "pa_v1" / "blueprint.xml"
NOON = datetime(2026, 11, 21, 20, 0, tzinfo=timezone.utc)
SESSION = "sess_contract_person1"


def rule(check: Rule) -> Rule:
    """Add a rule to the contract under its own name."""
    RULES[check.__name__] = check
    return check


class _SetReplies:
    """A seat that gives set replies, to build up some history."""

    def __init__(self, replies: Iterable[str]) -> None:
        self._replies: Iterator[str] = iter(replies)

    def narrate(self, viewport: Viewport) -> str:
        return next(self._replies)


def prompt_for(message: str, *earlier: tuple[str, str]) -> Viewport:
    """Build the app's real prompt for `message`, after these earlier `(said, replied)` turns."""
    store = SQLiteLedger(":memory:")
    try:
        seat = _SetReplies([replied for _, replied in earlier])
        engine = SkeinEngine(load_cartridge(CARTRIDGE), store, narrator_seat=seat)
        for said, _ in earlier:
            engine.run_turn(SESSION, said, now_utc=NOON)
        return engine.preview_viewport(SESSION, player_input=message, now_utc=NOON)[1]
    finally:
        store.close()


class JarCounter:
    """A registry with one made-up tool, which keeps every call it gets."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.registry = ToolRegistry()
        self.registry.register(
            ToolSpec(
                name="count_jars",
                description="Count the jars on a shelf.",
                parameters={
                    "type": "object",
                    "properties": {"shelf": {"type": "string"}},
                    "required": ["shelf"],
                    "additionalProperties": False,
                },
                handler=self._count,
            )
        )

    def _count(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(arguments))
        return {"jars": f"seventeen on the {arguments['shelf']} shelf"}


TOP = Call("count_jars", {"shelf": "top"})
LOW = Call("count_jars", {"shelf": "low"})


@rule
def returns_the_models_words(make_seat: MakeSeat) -> None:
    provider = Provider(Say("Hello, person1.\n\nHere's a list:\n- milk"))
    reply = make_seat(provider).narrate(prompt_for("hi"))
    assert reply == "Hello, person1.\n\nHere's a list:\n- milk", "the reply is the model's words, no more"
    assert len(provider.requests) == 1, "a reply without tags is still the reply, so there's no second call"


@rule
def takes_the_reply_out_of_its_tags(make_seat: MakeSeat) -> None:
    for sent, reply in (
        ("<emission>Hello.\n- milk</emission>", "Hello.\n- milk"),
        ("<emission>Hello.</emission", "Hello."),
        ("Hello.</emission>", "Hello."),
        ("Write <emission> before a reply.", "Write <emission> before a reply."),
    ):
        assert make_seat(Provider(Say(sent))).narrate(prompt_for("hi")) == reply


@rule
def passes_on_a_refusal(make_seat: MakeSeat) -> None:
    provider = Provider(Refuse("I can't help with that."))
    seat = make_seat(provider)
    assert seat.narrate(prompt_for("hi")) == "I can't help with that.", "a refusal is the model's answer"
    assert seat.last_error is None
    assert len(provider.requests) == 1, "the seat doesn't argue with it"


@rule
def sends_the_whole_prompt_in_order(make_seat: MakeSeat) -> None:
    prompt = prompt_for("third thing", ("first thing", "reply one"), ("second thing", "reply two"))
    provider = Provider(Say("ok"))
    make_seat(provider).narrate(prompt)
    sent = provider.requests[0].text
    frozen = prompt.frozen_half.decode("utf-8")
    pieces = [frozen, "first thing", "reply one", "second thing", "reply two", "third thing"]
    places = [sent.find(piece) for piece in pieces]
    assert -1 not in places, "nothing is left out, and the frozen half is sent word for word"
    assert places == sorted(places), "the frozen half goes first, then the history, then the new message"


@rule
def offers_every_tool_it_is_given(make_seat: MakeSeat) -> None:
    tools = build_default_tool_registry()
    provider = Provider(Say("ok"))
    make_seat(provider).narrate_with_tools(prompt_for("hi"), tools)
    assert sorted(provider.requests[0].tools) == list(tools.list_tools())


@rule
def runs_tools_through_the_given_registry(make_seat: MakeSeat) -> None:
    jars = JarCounter()
    provider = Provider(UseTools((TOP,)), Say("Seventeen."))
    reply = make_seat(provider).narrate_with_tools(prompt_for("how many jars?"), jars.registry)
    assert jars.calls == [{"shelf": "top"}], "the harness runs the tool, once, with the model's arguments"
    assert reply == "Seventeen."


@rule
def runs_every_tool_in_one_reply(make_seat: MakeSeat) -> None:
    jars = JarCounter()
    provider = Provider(UseTools((TOP, LOW)), Say("Thirty-four."))
    make_seat(provider).narrate_with_tools(prompt_for("how many jars?"), jars.registry)
    assert jars.calls == [{"shelf": "top"}, {"shelf": "low"}], "`add milk and eggs` is two calls in one reply"


@rule
def shows_the_model_what_its_tools_said(make_seat: MakeSeat) -> None:
    jars = JarCounter()
    prompt = prompt_for("how many jars?")
    provider = Provider(UseTools((TOP, LOW)), Say("ok"))
    make_seat(provider).narrate_with_tools(prompt, jars.registry)
    assert len(provider.requests) == 2, "the model gets another call after its tools ran"
    sent = provider.requests[1].text
    assert "seventeen on the top shelf" in sent and "seventeen on the low shelf" in sent
    assert prompt.frozen_half.decode("utf-8") in sent, "that call holds the frozen half too, unchanged"


@rule
def stops_a_runaway_tool_loop(make_seat: MakeSeat) -> None:
    provider = Provider(then=UseTools((TOP,)))
    seat = make_seat(provider)
    try:
        reply = seat.narrate_with_tools(prompt_for("how many jars?"), JarCounter().registry)
    except TooManyCalls as exc:
        raise AssertionError(str(exc)) from None
    assert reply or seat.last_error, "a turn that ran out of tool calls says so"


@rule
def keeps_nothing_between_calls(make_seat: MakeSeat) -> None:
    provider = Provider(Say("I won't tell."), Say("Hello."))
    seat = make_seat(provider)
    seat.narrate(prompt_for("person1's surprise party is on Friday"))
    seat.narrate(prompt_for("hi, person2 here"))
    sent = provider.requests[1].text
    assert "surprise party" not in sent and "I won't tell" not in sent, "one seat serves the whole house"


@rule
def gives_each_turn_its_own_copy(make_seat: MakeSeat) -> None:
    seat = make_seat(Provider(Say("One.", 300, 40), Say(""), Say("Three.", 500, 7)))
    first, second, third = seat.for_turn(), seat.for_turn(), seat.for_turn()
    assert [turn.narrate(prompt_for("hi")) for turn in (first, second, third)] == ["One.", "", "Three."]
    assert first.last_error is None and third.last_error is None and second.last_error
    assert (first.last_usage.input_tokens, third.last_usage.input_tokens) == (300, 500)
    assert seat.last_usage is None and seat.last_error is None, "the seat everyone shares never changes"
    if hasattr(seat, "max_output_tokens"):
        cap = seat.max_output_tokens
        first.max_output_tokens = 2 * cap
        assert (seat.max_output_tokens, second.max_output_tokens) == (cap, cap), "one long reply is one turn's"


@rule
def reports_an_outage(make_seat: MakeSeat) -> None:
    provider = Provider(then=Down())
    seat = make_seat(provider)
    assert seat.narrate(prompt_for("hi")) == "", "a failed call returns no text and raises nothing"
    assert isinstance(seat.last_error, str) and seat.last_error.strip(), "last_error says what happened"
    assert len(provider.requests) <= 4, "a few tries at most"

    seat = make_seat(Provider(Down(), then=Say("back")))
    replies = [seat.narrate(prompt_for("hi")) for _ in range(3)]
    assert replies[-1] == "back", "the seat works again as soon as its service does"
    assert seat.last_error is None, "a reply that worked clears the error"


@rule
def never_resends_after_a_timeout(make_seat: MakeSeat) -> None:
    provider = Provider(TimesOut(), Say("late"))
    seat = make_seat(provider)
    assert seat.narrate(prompt_for("hi")) == ""
    assert seat.last_error, "the person is told"
    assert len(provider.requests) == 1, "the first call may still be billed, so there's no second"


@rule
def never_resends_after_an_empty_reply(make_seat: MakeSeat) -> None:
    provider = Provider(Say(""), Say("second try"))
    seat = make_seat(provider)
    assert seat.narrate(prompt_for("hi")) == ""
    assert seat.last_error, "the person is told"
    assert len(provider.requests) == 1, "an empty reply was already billed, so there's no second call"


@rule
def a_cut_off_reply_runs_no_tool(make_seat: MakeSeat) -> None:
    jars = JarCounter()
    provider = Provider(CutOff("<emission>The jars are", (TOP,)), Say("again"))
    reply = make_seat(provider).narrate_with_tools(prompt_for("how many jars?"), jars.registry)
    assert jars.calls == [], "a tool call may be cut off half way, so it never runs"
    assert reply.startswith("The jars are"), "the text that did arrive is kept, without its tag"
    assert len(provider.requests) == 1


@rule
def adds_up_what_a_turn_used(make_seat: MakeSeat) -> None:
    provider = Provider(UseTools((TOP,), 300, 40), Say("ok", 500, 7))
    seat = make_seat(provider)
    seat.narrate_with_tools(prompt_for("how many jars?"), JarCounter().registry)
    used = seat.last_usage
    assert (used.input_tokens, used.output_tokens) == (800, 47), "every call of the turn counts"
    assert used.cached_tokens >= 0 and used.cache_write_tokens >= 0
    from_the_cache = used.cached_tokens + used.cache_write_tokens
    assert from_the_cache <= used.input_tokens, "input_tokens counts the cached ones too"
    assert list(used.tool_calls) == ["count_jars"]
    assert isinstance(used.service_tier, str)
    assert used.model == seat.model and seat.model.strip(), "the record names the model"


@rule
def runs_the_app(make_seat: MakeSeat) -> None:
    cartridge = load_cartridge(CARTRIDGE)
    tools = build_default_tool_registry(default_timezone=cartridge.timezone_name)
    note = UseTools((Call("save_note", {"list_name": "groceries", "item": "oat milk"}),))
    store = SQLiteLedger(":memory:")
    try:
        seat = make_seat(Provider(note, then=Down()))
        engine = SkeinEngine(cartridge, store, narrator_seat=seat, tool_registry=tools)
        failed = engine.run_turn(SESSION, "add oat milk", now_utc=NOON)
        assert failed.verdict == "model_error", "a failed call never becomes a saved reply"
        assert store.read_all(SESSION) == [], "and it saves nothing, the note included"

        seat = make_seat(Provider(note, Say("<emission>Added oat milk.</emission>")))
        engine = SkeinEngine(cartridge, store, narrator_seat=seat, tool_registry=tools)
        turn = engine.run_turn(SESSION, "add oat milk", now_utc=NOON)
        assert (turn.verdict, turn.emission) == ("commit", "Added oat milk.")
        assert turn.state.notes == {"groceries": ("oat milk",)}
        assert any("oat milk" in line for line in turn.receipts), "the app shows its own receipt"
        usage = store.read_all(SESSION)[-1].payload["usage"]
        assert usage["model"] == seat.model and usage["tool_calls"] == 1, "the record holds what it used"
    finally:
        store.close()
