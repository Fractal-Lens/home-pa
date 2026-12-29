"""P50b: every model seat keeps the seat contract, and every rule in it can fail.

To test a seat of your own, write a function like `openai_seat` below and add it to SEATS.
It builds your seat around `provider`, which stands in for the model's service: hand it a
`Request` for each call your seat makes, and turn the step it returns into what the real
service would send. If the service could never send that, call `pytest.skip`. Switch off any
waiting between tries. No test here uses the network or a key. Then run:

    python -m pytest -q tests/contracts/test_seat_contract.py

The rules are in seat_contract.py. example_seat.py is a small seat to start from.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
import json
from typing import Any
import urllib.error

import pytest

pytest.register_assert_rewrite("seat_contract")

from example_seat import ExampleSeat, Usage  # noqa: E402
from seat_contract import (  # noqa: E402
    RULES,
    Call,
    CutOff,
    Down,
    JarCounter,
    MakeSeat,
    Provider,
    Refuse,
    Request,
    Say,
    TimesOut,
    UseTools,
)

from adapters.openai_seat import OpenAINarratorSeat  # noqa: E402
from skein.tools.registry import ToolRegistry  # noqa: E402
from skein.viewport import Viewport  # noqa: E402


def openai_seat(provider: Provider) -> OpenAINarratorSeat:
    """The OpenAI seat, with the Responses API played by `provider`."""

    def read(payload: dict[str, Any]) -> Request:
        texts: list[str] = []
        for item in payload["input"]:
            texts += [part["text"] for part in item.get("content", ())]
            texts.append(item.get("output", ""))
        return Request("".join(texts), tuple(tool["name"] for tool in payload.get("tools", ())))

    def message(kind: str, key: str, text: str) -> dict[str, Any]:
        return {"type": "message", "content": [{"type": kind, key: text}]}

    def tool_calls(calls: Iterable[Call]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function_call",
                "call_id": f"call_{number}",
                "name": call.name,
                "arguments": json.dumps(dict(call.arguments)),
            }
            for number, call in enumerate(calls)
        ]

    def transport(url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        match provider(read(payload)):
            case Down():
                raise urllib.error.URLError("the service is down")
            case TimesOut():
                raise TimeoutError("the service took too long")
            case Refuse(text):
                return {"output": [message("refusal", "refusal", text)]}
            case CutOff(text, calls):
                return {
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "output": [message("output_text", "text", text), *tool_calls(calls)],
                }
            case Say(text, tokens_in, tokens_out):
                output = [message("output_text", "text", text)]
            case UseTools(calls, tokens_in, tokens_out):
                output = tool_calls(calls)
        return {"output": output, "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out}}

    return OpenAINarratorSeat(
        api_key="sk-test-fake",
        allow_untagged_fallback=True,
        transport=transport,
        sleep_fn=lambda seconds: None,
    )


def example_seat(provider: Provider, kind: type[ExampleSeat] = ExampleSeat) -> ExampleSeat:
    """The example seat, with its made-up service played by `provider`."""

    def tools(calls: Iterable[Call]) -> list[dict[str, Any]]:
        return [{"name": call.name, "arguments": dict(call.arguments)} for call in calls]

    def send(text: str, offered: tuple[str, ...]) -> dict[str, Any]:
        match provider(Request(text, offered)):
            case Down():
                raise ConnectionError("the service is down")
            case TimesOut():
                raise TimeoutError("the service took too long")
            case Refuse(words):
                return {"refused": words, "tokens_in": 100, "tokens_out": 20}
            case CutOff(words, calls):
                cut = {"say": words, "tools": tools(calls), "cut_off": True}
                return {**cut, "tokens_in": 100, "tokens_out": 20}
            case Say(words, tokens_in, tokens_out):
                return {"say": words, "tokens_in": tokens_in, "tokens_out": tokens_out}
            case UseTools(calls, tokens_in, tokens_out):
                return {"tools": tools(calls), "tokens_in": tokens_in, "tokens_out": tokens_out}

    return kind(send)


SEATS: dict[str, MakeSeat] = {
    "openai": openai_seat,
    "example": example_seat,
    # "yours": your_seat,
}


@pytest.fixture(autouse=True)
def _no_settings_from_outside(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_MODEL", "OPENAI_API_BASE", "OPENAI_CACHE_MARKERS", "MODEL_VERBOSITY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("rule", RULES)
@pytest.mark.parametrize("seat", SEATS)
def test_p50b_the_seat_keeps_every_rule(seat: str, rule: str) -> None:
    RULES[rule](SEATS[seat])


# --- Seats with one fault each. Every rule above must catch at least one of them. ---


class _AddsItsOwnWords(ExampleSeat):
    def read_reply(self, answer: dict[str, Any]) -> str:
        return f"Answer: {super().read_reply(answer)}"


class _LeavesTheTagsOn(ExampleSeat):
    def read_reply(self, answer: dict[str, Any]) -> str:
        return answer.get("say", "")


class _TakesARefusalForSilence(ExampleSeat):
    def read_reply(self, answer: dict[str, Any]) -> str:
        return super().read_reply({**answer, "refused": ""})


class _PutsTheFrozenHalfLast(ExampleSeat):
    def write_prompt(self, viewport: Viewport) -> str:
        return (viewport.moving_half + viewport.frozen_half).decode("utf-8")


class _HidesATool(ExampleSeat):
    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        return super().ask(text, offered[1:])


class _RunsItsOwnTools(ExampleSeat):
    def narrate_with_tools(self, viewport: Viewport, tool_registry: ToolRegistry | None) -> str:
        return super().narrate_with_tools(viewport, JarCounter().registry)


class _RunsOnlyTheFirstTool(ExampleSeat):
    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        answer = super().ask(text, offered)
        return {**answer, "tools": answer["tools"][:1]} if answer and "tools" in answer else answer


class _ForgetsWhatTheToolsSaid(ExampleSeat):
    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        return super().ask(text.split("\n[")[0], offered)


class _NeverStops(ExampleSeat):
    max_tool_rounds = 10_000


class _RemembersTheLastPerson(ExampleSeat):
    _before = ""

    def write_prompt(self, viewport: Viewport) -> str:
        self._before, before = super().write_prompt(viewport), self._before
        return self._before + before


class _GivesEveryTurnTheSameSeat(ExampleSeat):
    def for_turn(self) -> ExampleSeat:
        return self


class _HidesAnOutage(ExampleSeat):
    def narrate_with_tools(self, viewport: Viewport, tool_registry: ToolRegistry | None) -> str:
        return super().narrate_with_tools(viewport, tool_registry) or "Sorry, say that again?"


class _GivesUpForGood(ExampleSeat):
    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        answer = super().ask(text, offered)
        if answer is None:
            self._send = lambda text, offered: {"tokens_in": 0, "tokens_out": 0}
        return answer


class _ResendsAfterATimeout(ExampleSeat):
    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        return super().ask(text, offered) or super().ask(text, offered)


class _ResendsAfterAnEmptyReply(ExampleSeat):
    def read_reply(self, answer: dict[str, Any]) -> str:
        return super().read_reply(answer) or super().read_reply(self._send("again", ()))


class _RunsACutOffTool(ExampleSeat):
    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        answer = super().ask(text, offered)
        return {**answer, "cut_off": False} if answer else None


class _CountsOnlyTheLastCall(ExampleSeat):
    def read_reply(self, answer: dict[str, Any]) -> str:
        used = self.last_usage.tool_calls if self.last_usage else ()
        self.last_usage = Usage(self.model, answer["tokens_in"], answer["tokens_out"], used)
        return super().read_reply(answer)


class _CountsCachedTokensApart(ExampleSeat):
    def read_reply(self, answer: dict[str, Any]) -> str:
        if self.last_usage:
            self.last_usage = replace(self.last_usage, cached_tokens=600, cache_write_tokens=300)
        return super().read_reply(answer)


class _AnswersWithTheError(ExampleSeat):
    def narrate_with_tools(self, viewport: Viewport, tool_registry: ToolRegistry | None) -> str:
        return super().narrate_with_tools(viewport, tool_registry) or str(self.last_error)


FAULTY: dict[type[ExampleSeat], str] = {
    _AddsItsOwnWords: "returns_the_models_words",
    _LeavesTheTagsOn: "takes_the_reply_out_of_its_tags",
    _TakesARefusalForSilence: "passes_on_a_refusal",
    _PutsTheFrozenHalfLast: "sends_the_whole_prompt_in_order",
    _HidesATool: "offers_every_tool_it_is_given",
    _RunsItsOwnTools: "runs_tools_through_the_given_registry",
    _RunsOnlyTheFirstTool: "runs_every_tool_in_one_reply",
    _ForgetsWhatTheToolsSaid: "shows_the_model_what_its_tools_said",
    _NeverStops: "stops_a_runaway_tool_loop",
    _RemembersTheLastPerson: "keeps_nothing_between_calls",
    _GivesEveryTurnTheSameSeat: "gives_each_turn_its_own_copy",
    _HidesAnOutage: "reports_an_outage",
    _GivesUpForGood: "reports_an_outage",
    _ResendsAfterATimeout: "never_resends_after_a_timeout",
    _ResendsAfterAnEmptyReply: "never_resends_after_an_empty_reply",
    _RunsACutOffTool: "a_cut_off_reply_runs_no_tool",
    _CountsOnlyTheLastCall: "adds_up_what_a_turn_used",
    _CountsCachedTokensApart: "adds_up_what_a_turn_used",
    _AnswersWithTheError: "runs_the_app",
}


@pytest.mark.parametrize("fault", FAULTY, ids=lambda fault: fault.__name__.strip("_"))
def test_p50b_a_faulty_seat_is_caught(fault: type[ExampleSeat]) -> None:
    with pytest.raises(AssertionError):
        RULES[FAULTY[fault]](lambda provider: example_seat(provider, fault))


def test_p50b_every_rule_has_a_fault_that_breaks_it() -> None:
    assert set(FAULTY.values()) == set(RULES)
