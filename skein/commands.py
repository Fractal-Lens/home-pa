"""Local `skein:` command router and built-in commands (`diagnostic`, `tools`, `command`, `notes`).

Intercepts case-insensitive `skein:` commands (with optional whitespace after the colon,
e.g. `skein: diagnostic`, `SKEIN: diagnostic`, `Skein:help`) before any model call or
ledger write. Unknown commands return a short local reply and never reach the model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
import re
from typing import Any

from skein.engine import SkeinEngine
from skein.layers import FROZEN_LAYERS, LAYER_P0, LAYER_P1, LAYER_P2, LAYER_P3, LAYER_P4

_COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*(?:\s+[a-z][a-z0-9_-]*)*$")
_COMMAND_INPUT_RE = re.compile(
    r"^skein:\s*([a-z][a-z0-9_-]*(?:\s+[a-z][a-z0-9_-]*)*)$",
    re.IGNORECASE,
)
_UNKNOWN_COMMAND_REPLY = "Unknown command. Try skein: commands"


@dataclass(frozen=True)
class CommandContext:
    """Read-only context passed to a local `skein:` command handler."""

    engine: SkeinEngine
    session_id: str
    seat: Any | None = None
    now_utc: datetime | None = None
    registry: CommandRegistry | None = None


@dataclass(frozen=True)
class CommandResult:
    """Outcome of dispatching a local `skein:` command."""

    command: str
    output: str
    ok: bool = True


CommandHandler = Callable[[CommandContext], str]


@dataclass(frozen=True)
class CommandSpec:
    """Declarative metadata for one registered local `skein:` command.

    `read_only=True` means the command never writes to the ledger and never
    changes shared state, so the web server may dispatch it before taking
    `turn_lock`. Any command that starts writing (for example, saving its
    readout to history) must drop `read_only` (leave it `False`).
    """

    name: str
    handler: CommandHandler
    description: str = ""
    aliases: tuple[str, ...] = ()
    read_only: bool = False


def parse_command(raw_input: str) -> str | None:
    """Parse a case-insensitive `skein:` command, or return None for normal chat.

    Matches `skein:` (any case) followed by optional whitespace and a command name
    (including multi-word commands like `Skein: clear cache`), returning the
    normalized lowercase command name. Non-command messages return None.
    """
    if not isinstance(raw_input, str):
        return None
    stripped = raw_input.strip()
    match = _COMMAND_INPUT_RE.fullmatch(stripped)
    if not match:
        return None
    return " ".join(match.group(1).lower().split())


def _estimate_tokens(payload_bytes: bytes) -> int:
    """Deterministic zero-dependency token estimate (~4 UTF-8 bytes per token)."""
    if not payload_bytes:
        return 0
    return max(1, (len(payload_bytes) + 3) // 4)


def diagnostic_handler(ctx: CommandContext) -> str:
    """Render a read-only diagnostic readout without calling OpenAI or writing SQLite."""
    state, vp = ctx.engine.preview_viewport(ctx.session_id, now_utc=ctx.now_utc)
    cartridge = ctx.engine.cartridge

    seat = ctx.seat
    model = getattr(seat, "model", "offline") if seat is not None else "offline"
    tier = getattr(seat, "service_tier", "n/a") if seat is not None else "n/a"
    reasoning = getattr(seat, "reasoning_effort", "n/a") if seat is not None else "n/a"
    verbosity = getattr(seat, "verbosity", "n/a") if seat is not None else "n/a"

    layer_labels = {
        LAYER_P0: "P0 (Kernel)   ",
        LAYER_P1: "P1 (Cartridge)",
        LAYER_P2: "P2 (User)     ",
        LAYER_P3: "P3 (Session)  ",
    }

    frozen_bytes_total = sum(len(vp.layers[k]) for k in FROZEN_LAYERS)
    frozen_tok_total = _estimate_tokens(vp.frozen_half)
    p4_bytes = len(vp.layers[LAYER_P4])
    p4_tok = _estimate_tokens(vp.layers[LAYER_P4])

    active_tools = (
        ctx.engine.tool_registry.list_tools()
        if ctx.engine.tool_registry is not None
        else ()
    )
    tools_label = ", ".join(active_tools) if active_tools else "none"

    lines = [
        "Skein Diagnostic",
        "----------------",
        f"Model: {model} (service_tier={tier}, reasoning={reasoning}, verbosity={verbosity})",
        f"Tools: {tools_label}",
        (
            f"Session: {ctx.session_id} | Cartridge: {cartridge.cartridge_id}@{cartridge.version} "
            f"| Band: {state.active_band_id} | Turns: {state.turns}"
        ),
        f"Frozen Prefix Hash (P0-P3): {vp.frozen_fingerprint}",
        "Estimated Layer Tokens:",
    ]

    for layer in FROZEN_LAYERS:
        raw_len = len(vp.layers[layer])
        est_tok = _estimate_tokens(vp.layers[layer])
        lines.append(f"  {layer_labels[layer]}: ~{est_tok} tok ({raw_len} B)")

    lines.append(f"  P0-P3 Total   : ~{frozen_tok_total} tok ({frozen_bytes_total} B)")
    lines.append(f"  P4 (Moving)   : ~{p4_tok} tok ({p4_bytes} B)")

    last_usage_block: Mapping[str, Any] | None = None
    for entry in reversed(ctx.engine.ledger.read_all(ctx.session_id)):
        if entry.event_type == "turn_committed":
            raw_usage = entry.payload.get("usage")
            if isinstance(raw_usage, Mapping):
                last_usage_block = raw_usage
            break

    if last_usage_block is not None:
        in_tok = int(last_usage_block.get("input_tokens") or 0)
        cached_tok = int(last_usage_block.get("cached_tokens") or 0)
        cache_write = int(last_usage_block.get("cache_write_tokens") or 0)
        out_tok = int(last_usage_block.get("output_tokens") or 0)
        lines.append(
            "Last OpenAI Usage: "
            f"input={in_tok} "
            f"(cached={cached_tok}, cache_write={cache_write}) | "
            f"output={out_tok}"
        )
    else:
        lines.append("Last OpenAI Usage: none yet")

    return "\n".join(lines)


def tools_handler(ctx: CommandContext) -> str:
    """Dynamically list every registered local tool and a brief description."""
    registry = ctx.engine.tool_registry
    if registry is None and ctx.seat is not None:
        registry = getattr(ctx.seat, "tool_registry", None)

    if registry is None or not registry.list_specs():
        return "Available Tools\n---------------\nNo tools are currently registered."

    specs = registry.list_specs()
    lines = [
        f"Available Tools ({len(specs)})",
        "-" * 20,
    ]
    for spec in specs:
        lines.append(f"- {spec.name}: {spec.description}")
    return "\n".join(lines)


def notes_handler(ctx: CommandContext) -> str:
    """Print every saved list and its items from the ledger with zero model calls."""
    _, state = ctx.engine.replay_state(ctx.session_id)
    if not state.notes:
        return "No lists yet."

    lines: list[str] = []
    for list_name, items in state.notes.items():
        lines.append(f"{list_name}:")
        for item in items:
            lines.append(f"  - {item}")
    return "\n".join(lines)


def commands_handler(ctx: CommandContext) -> str:
    """Dynamically list every registered local `skein:` command and what it does."""
    registry = ctx.registry
    if registry is None:
        registry = build_default_registry()

    specs = registry.list_specs()
    lines = [
        f"Available Skein Commands ({len(specs)})",
        "-" * 28,
    ]
    for spec in specs:
        alias_suffix = (
            f" (alias: {', '.join(f'skein: {a}' for a in spec.aliases)})"
            if spec.aliases
            else ""
        )
        desc = spec.description or "Local harness command."
        lines.append(f"- skein: {spec.name}{alias_suffix} — {desc}")
    return "\n".join(lines)


class CommandRegistry:
    """Extensible registry for local `skein:` commands."""

    def __init__(self) -> None:
        self._specs: dict[str, CommandSpec] = {}
        self._lookup: dict[str, CommandSpec] = {}

    def register(
        self,
        name: str,
        handler: CommandHandler,
        *,
        description: str = "",
        aliases: Sequence[str] = (),
        read_only: bool = False,
    ) -> None:
        """Register an all-lowercase command name (single or multi-word) and optional aliases."""
        normalized = " ".join(name.strip().split())
        if not _COMMAND_NAME_RE.fullmatch(normalized):
            raise ValueError(
                f"command name {name!r} must be strictly lowercase letters/digits/spaces"
            )

        clean_aliases: list[str] = []
        for alias in aliases:
            norm_alias = " ".join(alias.strip().split())
            if not _COMMAND_NAME_RE.fullmatch(norm_alias):
                raise ValueError(
                    f"command alias {alias!r} must be strictly lowercase letters/digits/spaces"
                )
            if norm_alias != normalized and norm_alias not in clean_aliases:
                clean_aliases.append(norm_alias)

        spec = CommandSpec(
            name=normalized,
            handler=handler,
            description=description.strip(),
            aliases=tuple(clean_aliases),
            read_only=bool(read_only),
        )
        self._specs[normalized] = spec
        self._lookup[normalized] = spec
        for a in clean_aliases:
            self._lookup[a] = spec

    def get_spec(self, command_name: str) -> CommandSpec | None:
        """Look up a registered CommandSpec by canonical name or alias."""
        return self._lookup.get(command_name)

    def list_commands(self) -> tuple[str, ...]:
        """Return all registered canonical command names in sorted order."""
        return tuple(sorted(self._specs))

    def list_specs(self) -> tuple[CommandSpec, ...]:
        """Return all registered CommandSpecs in sorted order."""
        return tuple(self._specs[name] for name in sorted(self._specs))

    def dispatch(self, raw_input: str, ctx: CommandContext) -> CommandResult | None:
        """Execute a matching `skein:` command, or return None if input is normal chat."""
        cmd = parse_command(raw_input)
        if cmd is None:
            return None

        spec = self._lookup.get(cmd)
        if spec is None:
            return CommandResult(
                command=cmd,
                output=_UNKNOWN_COMMAND_REPLY,
                ok=False,
            )

        effective_ctx = ctx if ctx.registry is not None else replace(ctx, registry=self)
        return CommandResult(
            command=spec.name,
            output=spec.handler(effective_ctx),
            ok=True,
        )


def build_default_registry() -> CommandRegistry:
    """Create the default Skein local command registry."""
    registry = CommandRegistry()
    registry.register(
        "diagnostic",
        diagnostic_handler,
        description="Show active model config, session info, P0-P4 token breakdown, frozen hash, and last OpenAI usage.",
        read_only=True,
    )
    registry.register(
        "tools",
        tools_handler,
        description="List every registered local/web tool and a one-line description of what it does.",
        read_only=True,
    )
    registry.register(
        "notes",
        notes_handler,
        description="Show every saved list and its items replayed directly from the ledger.",
        read_only=True,
    )
    registry.register(
        "command",
        commands_handler,
        description="List every available local skein: command and what it does.",
        aliases=("commands",),
        read_only=True,
    )
    return registry
