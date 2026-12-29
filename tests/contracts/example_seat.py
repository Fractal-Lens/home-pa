"""A small model seat for a made-up service, to start a connector of your own from.

The service takes one long text and the names of the tools on offer. It answers with a dict
that has `tokens_in`, `tokens_out` and one of these:

- `say`, the reply. `cut_off` is there too when the reply hit its length limit.
- `refused`, the words it declines in.
- `tools`, a list of `{"name": ..., "arguments": ...}`.
"""

from __future__ import annotations

from collections.abc import Callable
import copy
from dataclasses import dataclass
import json
from typing import Any

from adapters.openai_seat import extract_emission
from skein.ingress import strip_stray_reply_tags
from skein.tools.registry import ToolRegistry
from skein.viewport import Viewport

SendFn = Callable[[str, tuple[str, ...]], dict[str, Any]]


@dataclass(frozen=True)
class Usage:
    """What one turn used, in the shape the engine records."""

    model: str
    input_tokens: int
    output_tokens: int
    tool_calls: tuple[str, ...]
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    service_tier: str = "default"


class ExampleSeat:
    """A whole `NarratorSeat`, small enough to read in one go."""

    model = "example-small"
    max_tool_rounds = 4

    def __init__(self, send: SendFn) -> None:
        self._send = send
        self.last_error: str | None = None
        self.last_usage: Usage | None = None

    def for_turn(self) -> ExampleSeat:
        """A copy for one turn, so two people's turns can run side by side."""
        return copy.copy(self)

    def narrate(self, viewport: Viewport) -> str:
        return self.narrate_with_tools(viewport, None)

    def narrate_with_tools(self, viewport: Viewport, tool_registry: ToolRegistry | None) -> str:
        self.last_error = None
        self.last_usage = None
        text = self.write_prompt(viewport)
        offered = tool_registry.list_tools() if tool_registry is not None else ()
        tokens_in = tokens_out = 0
        used: list[str] = []

        for _ in range(self.max_tool_rounds + 1):
            answer = self.ask(text, offered)
            if answer is None:
                return ""
            tokens_in += answer["tokens_in"]
            tokens_out += answer["tokens_out"]
            self.last_usage = Usage(self.model, tokens_in, tokens_out, tuple(used))
            if tool_registry is None or "tools" not in answer or answer.get("cut_off"):
                return self.read_reply(answer)
            for call in answer["tools"]:
                result = tool_registry.execute(call["name"], call["arguments"])
                used.append(call["name"])
                text += f"\n[{call['name']} returned {json.dumps(result, ensure_ascii=False)}]"

        self.last_error = "The model kept asking for tools and never answered."
        return ""

    def write_prompt(self, viewport: Viewport) -> str:
        """Put the frozen half first, so a service that caches prompts can reuse it."""
        return (viewport.frozen_half + viewport.moving_half).decode("utf-8")

    def ask(self, text: str, offered: tuple[str, ...]) -> dict[str, Any] | None:
        """Make one call. If it fails, say why in `last_error` and return None."""
        try:
            return self._send(text, offered)
        except TimeoutError:
            self.last_error = "The model took too long to answer. Try again."
        except OSError:
            self.last_error = "The model couldn't be reached. Try again."
        return None

    def read_reply(self, answer: dict[str, Any]) -> str:
        """Return the reply without its tags."""
        said = answer.get("refused") or answer.get("say") or ""
        reply = strip_stray_reply_tags(extract_emission(said) or said)
        if not reply:
            self.last_error = "The model sent back an empty reply."
        return reply
