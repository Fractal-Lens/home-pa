"""The web app: it serves the page, checks who's asking, and hands each message to the harness.

Run it on your own computer with:
    python app.py

Opens at http://localhost:8000 and runs `SkeinEngine`,
`cartridges/pa_v1/blueprint.xml`, `adapters/openai_seat.py`, and
the `pa_chat.sqlite3` ledger database (`python chat.py` defaults to `pa_dev.sqlite3`).

Security controls (Promise P5):
- Enforces allowed `Host` headers (loopback by default + `ALLOWED_HOSTS` config).
- Enforces `Content-Type: application/json` on `POST /api/chat`.
- Supports Firebase "Sign in with Google" with a config-driven `ALLOWED_EMAILS`
  household allow-list; refuses to bind non-loopback public interfaces without auth.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import traceback
from typing import Any
from urllib.parse import parse_qs, urlsplit

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from adapters.auth_base import (
    DEFAULT_AUTH_PROVIDER,
    AuthProvider,
    InternetIdentityProvider,
    TokenCache,
    derive_identity_session_id,
)
from adapters.env import load_dotenv
from adapters.firebase_auth import (
    FirebaseAuthGuard,
    FirebaseAuthProvider,
    FirebaseWebConfig,
    load_firebase_web_config,
    parse_allowed_emails,
    parse_allowed_hosts,
)
from adapters.openai_seat import (
    DEFAULT_MODEL,
    OpenAINarratorSeat,
    check_model_allowed,
    resolve_model_name,
)
from skein import (
    CartridgeValidationError,
    CommandContext,
    CommandRegistry,
    NarratorSeat,
    SQLiteLedger,
    SkeinEngine,
    SkeinIntegrityError,
    ToolRegistry,
    build_default_registry,
    build_default_tool_registry,
    check_tool_lines,
    load_cartridge,
    parse_command,
    turn_receipts,
    turns_with_lists,
)
from skein.ingress import strip_stray_reply_tags

DEFAULT_CARTRIDGE = REPO_ROOT / "cartridges" / "pa_v1" / "blueprint.xml"
DEFAULT_DB = REPO_ROOT / "pa_chat.sqlite3"
DEFAULT_ENV = REPO_ROOT / ".env"
DEFAULT_SESSION = "sess_local_pa_default"
DEFAULT_LONG_OUTPUT_TOKENS = 6000
WEB_DIR = REPO_ROOT / "web"
WEB_INDEX = WEB_DIR / "index.html"
WEB_MANIFEST = WEB_DIR / "manifest.webmanifest"
WEB_SW = WEB_DIR / "sw.js"
WEB_ICONS_DIR = WEB_DIR / "icons"
_ALLOWED_ICONS = frozenset({"icon-192.png", "icon-512.png", "icon-512-maskable.png"})
DEFAULT_HISTORY_LIMIT = 50
MAX_HISTORY_LIMIT = 200

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_REQUEST_BODY_BYTES = 32_768  # Allows a full 16 KB message plus JSON envelope/escaping.
REQUEST_SOCKET_TIMEOUT_S = 30
_CLIENT_DISCONNECT_ERRORS = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
_FRIENDLY_INTEGRITY_ERROR = (
    "The assistant stopped this message for a safety check. "
    "Ask whoever runs it to look at the server."
)
_DEFAULT_RETRY_OFFER = "Hmm, that one didn't make it through. Want me to try again?"


def _extract_hostname(host_header: str | None) -> str:
    """Extract lowercase hostname from an HTTP Host header (stripping port)."""
    raw = (host_header or "").strip().lower()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        if end == -1:
            return ""
        return raw[1:end].strip()
    if ":" in raw:
        return raw.rsplit(":", 1)[0].strip().rstrip(".")
    return raw.rstrip(".")


def _read_history(db_path: Path, cartridge_path: Path, session_id: str) -> list[dict[str, str]]:
    ledger = SQLiteLedger(db_path)
    try:
        engine = SkeinEngine(load_cartridge(cartridge_path), ledger)
        entries, _ = engine.replay_state(session_id)
        messages: list[dict[str, str]] = []
        for entry in entries:
            if entry.event_type != "turn_committed":
                continue
            user_text = str(entry.payload.get("player_input", "")).strip()
            assistant_text = strip_stray_reply_tags(str(entry.payload.get("emission", "")))
            if user_text:
                messages.append({"role": "user", "text": user_text})
            if assistant_text:
                messages.append({"role": "assistant", "text": assistant_text})
        return messages
    finally:
        ledger.close()


def _read_history_with_receipts(
    db_path: Path, cartridge_path: Path, session_id: str
) -> tuple[list[dict[str, str]], list[list[str]]]:
    ledger = SQLiteLedger(db_path)
    try:
        engine = SkeinEngine(load_cartridge(cartridge_path), ledger)
        entries, _ = engine.replay_state(session_id)
        messages: list[dict[str, str]] = []
        receipts: list[list[str]] = []
        for tc_entries, turn_entry, turn_lists in turns_with_lists(entries):
            user_text = str(turn_entry.payload.get("player_input", "")).strip()
            assistant_text = strip_stray_reply_tags(str(turn_entry.payload.get("emission", "")))
            if user_text:
                messages.append({"role": "user", "text": user_text})
                receipts.append([])
            if assistant_text:
                messages.append({"role": "assistant", "text": assistant_text})
                receipts.append(list(turn_receipts(tc_entries, turn_entry, turn_lists)))
        return messages, receipts
    finally:
        ledger.close()


def _parse_long_output_tokens() -> int:
    """Parse env `LONG_OUTPUT_TOKENS` (positive whole number; default 6000)."""
    raw = os.environ.get("LONG_OUTPUT_TOKENS", "").strip()
    if not raw:
        return DEFAULT_LONG_OUTPUT_TOKENS
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"Invalid LONG_OUTPUT_TOKENS={raw!r}; expected a positive whole number"
        ) from exc
    if parsed <= 0:
        raise ValueError(
            f"Invalid LONG_OUTPUT_TOKENS={raw!r}; expected a positive whole number"
        )
    return parsed


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Path = DEFAULT_DB,
    session_id: str = DEFAULT_SESSION,
    cartridge_path: Path = DEFAULT_CARTRIDGE,
    narrator_seat: NarratorSeat | None = None,
    command_registry: CommandRegistry | None = None,
    tool_registry: ToolRegistry | None = None,
    auth_guard: FirebaseAuthGuard | None = None,
    auth_provider: AuthProvider | None = None,
    auth_provider_name: str | None = None,
    allowed_emails: Iterable[str] | Callable[[], Iterable[str]] | None = None,
    allowed_hosts: Iterable[str] | None = None,
    require_auth: bool = False,
    session_secret: str | None = None,
    token_cache: TokenCache | None = None,
) -> ThreadingHTTPServer:
    """Create a thread-safe HTTP server wired to SkeinEngine, SQLite, and pluggable auth."""
    long_output_tokens = _parse_long_output_tokens()
    bind_host = host.strip().lower()
    is_loopback = bind_host in _LOOPBACK_HOSTS

    configured_hosts = (
        parse_allowed_hosts(allowed_hosts)
        if allowed_hosts is not None
        else parse_allowed_hosts(os.environ.get("ALLOWED_HOSTS"))
    )

    provider_name = (
        auth_provider_name
        if auth_provider_name is not None
        else os.environ.get("AUTH_PROVIDER", "")
    ).strip().lower() or DEFAULT_AUTH_PROVIDER

    if auth_provider is None and auth_guard is None:
        if provider_name == "internet_identity":
            InternetIdentityProvider()
        elif provider_name != "firebase":
            raise ValueError(
                f"Unsupported AUTH_PROVIDER={provider_name!r}; "
                "expected 'firebase' or 'internet_identity'."
            )

    def _current_allowed_emails() -> frozenset[str]:
        if allowed_emails is not None:
            raw = allowed_emails() if callable(allowed_emails) else allowed_emails
            return parse_allowed_emails(raw)
        if auth_guard is not None:
            return parse_allowed_emails(auth_guard.allowed_emails)
        return parse_allowed_emails(os.environ.get("ALLOWED_EMAILS"))

    initial_allowed = _current_allowed_emails()
    auth_enabled = bool(initial_allowed) or auth_provider is not None or auth_guard is not None
    if (require_auth or not is_loopback or bool(configured_hosts)) and not initial_allowed:
        raise ValueError(
            "Refusing to start without auth allow-list when --require-auth, "
            "a non-loopback bind host, or ALLOWED_HOSTS is configured "
            "(configure ALLOWED_EMAILS in .env or environment)."
        )

    active_provider: AuthProvider | None = None
    firebase_web_config: FirebaseWebConfig = load_firebase_web_config()
    if auth_enabled:
        if auth_provider is not None:
            active_provider = auth_provider
            maybe_cfg = getattr(auth_provider, "web_config", None)
            if isinstance(maybe_cfg, FirebaseWebConfig):
                firebase_web_config = maybe_cfg
        elif auth_guard is not None:
            active_provider = auth_guard.provider
            firebase_web_config = auth_guard.web_config
        else:
            active_provider = FirebaseAuthProvider(web_config=firebase_web_config)

    resolved_session_secret = (
        session_secret
        if session_secret is not None
        else os.environ.get("SESSION_SECRET", "")
    ).strip()
    if active_provider is not None and not resolved_session_secret:
        raise ValueError(
            "Refusing to start with authentication enabled without SESSION_SECRET "
            "(configure SESSION_SECRET in .env or environment)."
        )

    cache = token_cache if token_cache is not None else TokenCache()

    permitted_hosts = _LOOPBACK_HOSTS | configured_hosts
    if bind_host and bind_host != "0.0.0.0":
        permitted_hosts = permitted_hosts | {bind_host}

    cartridge = load_cartridge(cartridge_path)

    # Promise P14: verify cartridge & kernel versions against every existing
    # session in the ledger (plus the configured default session) at startup,
    # and lazily on first use of any brand-new per-user session (once per
    # session per process, guarded by session_init_lock).
    initialized_sessions: set[str] = set()
    session_init_lock = threading.Lock()

    startup_ledger = SQLiteLedger(db_path)
    try:
        startup_engine = SkeinEngine(cartridge, startup_ledger)
        sessions_to_check = list(dict.fromkeys([session_id, *startup_ledger.list_sessions()]))
        for sid_to_check in sessions_to_check:
            try:
                startup_engine.ensure_startup_releases(sid_to_check)
                initialized_sessions.add(sid_to_check)
            except SkeinIntegrityError:
                # Ledger corruption/tamper is surfaced cleanly on HTTP requests (Promise P7).
                pass
    finally:
        startup_ledger.close()

    def _ensure_session_ready(active_session: str) -> None:
        if active_session in initialized_sessions:
            return
        with session_init_lock:
            if active_session in initialized_sessions:
                return
            init_ledger = SQLiteLedger(db_path)
            try:
                init_engine = SkeinEngine(cartridge, init_ledger)
                init_engine.ensure_startup_releases(active_session)
            finally:
                init_ledger.close()
            initialized_sessions.add(active_session)

    tools = (
        tool_registry
        if tool_registry is not None
        else build_default_tool_registry(
            db_path=db_path,
            default_timezone=cartridge.timezone_name,
            session_id=session_id,
        )
    )
    seat = (
        narrator_seat
        if narrator_seat is not None
        else OpenAINarratorSeat(allow_untagged_fallback=True, tool_registry=tools)
    )
    commands = command_registry if command_registry is not None else build_default_registry()
    long_next_sessions: set[str] = set()
    if "long" not in commands.list_commands():
        def _long_handler(ctx: CommandContext) -> str:
            long_next_sessions.add(ctx.session_id)
            return "Next reply can run long."

        commands.register(
            "long",
            _long_handler,
            description="Raise the output token cap for your next chat reply.",
            read_only=False,
        )
    html_bytes = WEB_INDEX.read_bytes()
    manifest_bytes = WEB_MANIFEST.read_bytes()
    sw_bytes = WEB_SW.read_bytes()
    icon_bytes_map: dict[str, bytes] = {
        icon_name: (WEB_ICONS_DIR / icon_name).read_bytes()
        for icon_name in _ALLOWED_ICONS
    }
    turn_lock = threading.Lock()
    person_locks: dict[str, threading.Lock] = {}

    def _lock_for(active_session: str) -> threading.Lock:
        """One turn at a time for each person, so nobody waits for someone else's reply.

        Turns that overlap need a seat each. A seat that can't give one (`for_turn`) keeps
        one turn at a time for the whole house, or their usage and errors would mix.
        """
        if not hasattr(seat, "for_turn"):
            return turn_lock
        return person_locks.setdefault(active_session, threading.Lock())

    class ChatHandler(BaseHTTPRequestHandler):
        timeout = REQUEST_SOCKET_TIMEOUT_S

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep terminal output quiet during normal chatting.
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                req_path = urlsplit(self.path).path
                if req_path.startswith("/api/"):
                    self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except _CLIENT_DISCONNECT_ERRORS:
                return

        def _send_bytes(
            self,
            status: int,
            content_type: str,
            body: bytes,
            *,
            cache_control: str | None = None,
        ) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                if cache_control:
                    self.send_header("Cache-Control", cache_control)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except _CLIENT_DISCONNECT_ERRORS:
                return

        def _check_host(self) -> bool:
            req_host = _extract_hostname(self.headers.get("Host"))
            if not req_host or req_host not in permitted_hosts:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden host header."})
                return False
            return True

        def _check_origin(self) -> bool:
            raw_origin = self.headers.get("Origin")
            if raw_origin is None:
                return True
            parsed_origin = urlsplit(raw_origin.strip())
            scheme = parsed_origin.scheme.lower()
            origin_host = (parsed_origin.hostname or "").strip().lower().rstrip(".")
            if scheme not in ("http", "https") or not origin_host or origin_host not in permitted_hosts:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden origin header."})
                return False
            return True

        def _authenticate_session(self) -> str | None:
            if active_provider is None:
                return session_id

            auth_header = self.headers.get("Authorization")
            if not auth_header or not auth_header.strip():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Sign in required."})
                return None

            parts = auth_header.strip().split(None, 1)
            if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid Authorization header."})
                return None

            raw_token = parts[1].strip()
            identity = cache.get(raw_token)
            if identity is None:
                try:
                    identity = active_provider.verify(raw_token)
                except Exception:
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "Invalid or expired sign-in token."},
                    )
                    return None
                cache.put(raw_token, identity)

            # Enforce ALLOWED_EMAILS + email_verified on every request (even on cache hits).
            email = identity.email.strip().lower()
            if not email or not identity.email_verified:
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "A verified account email is required."},
                )
                return None

            if email not in _current_allowed_emails():
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "This account is not authorized to access this assistant."},
                )
                return None

            return derive_identity_session_id(identity, resolved_session_secret)

        def _handle_unexpected_error(self) -> None:
            traceback.print_exc(file=sys.stderr)
            try:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "Something went wrong on the server."},
                )
            except OSError:
                pass

        def do_GET(self) -> None:  # noqa: N802
            try:
                self._handle_get()
            except Exception:
                self._handle_unexpected_error()

        def _handle_get(self) -> None:
            if not self._check_host() or not self._check_origin():
                return

            parsed = urlsplit(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_bytes)
                return

            if path == "/manifest.webmanifest":
                self._send_bytes(
                    HTTPStatus.OK,
                    "application/manifest+json; charset=utf-8",
                    manifest_bytes,
                )
                return

            if path == "/sw.js":
                self._send_bytes(
                    HTTPStatus.OK,
                    "text/javascript; charset=utf-8",
                    sw_bytes,
                    cache_control="no-cache",
                )
                return

            if path.startswith("/icons/"):
                icon_name = path[len("/icons/") :]
                if (
                    "/" in icon_name
                    or "\\" in icon_name
                    or ".." in icon_name
                    or icon_name not in icon_bytes_map
                ):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                self._send_bytes(HTTPStatus.OK, "image/png", icon_bytes_map[icon_name])
                return

            if path == "/api/auth-config":
                env_auth_domain = os.environ.get("FIREBASE_AUTH_DOMAIN", "").strip()
                if active_provider is not None:
                    fb_dict = firebase_web_config.to_public_dict()
                    if env_auth_domain:
                        fb_dict["authDomain"] = env_auth_domain
                    resolved_auth_domain = fb_dict.get("authDomain", "")
                else:
                    fb_dict = {}
                    resolved_auth_domain = env_auth_domain or firebase_web_config.auth_domain
                payload: dict[str, Any] = {
                    "auth_required": active_provider is not None,
                    "auth_provider": active_provider.name if active_provider is not None else provider_name,
                    "authDomain": resolved_auth_domain,
                    "firebase": fb_dict,
                    "ui": {
                        "retry_offer": cartridge.authored_lines.get(
                            "retry_offer",
                            _DEFAULT_RETRY_OFFER,
                        ),
                    },
                }
                self._send_json(HTTPStatus.OK, payload)
                return

            if path == "/api/history":
                active_session = self._authenticate_session()
                if active_session is None:
                    return
                limit = DEFAULT_HISTORY_LIMIT
                qs = parse_qs(parsed.query)
                if "limit" in qs and qs["limit"]:
                    try:
                        req_limit = int(qs["limit"][0])
                    except ValueError:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid limit parameter"})
                        return
                    if req_limit <= 0:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "limit must be positive"})
                        return
                    limit = min(req_limit, MAX_HISTORY_LIMIT)
                try:
                    _ensure_session_ready(active_session)
                    all_messages, all_receipts = _read_history_with_receipts(
                        db_path, cartridge_path, active_session
                    )
                except SkeinIntegrityError as exc:
                    print(f"[integrity error] {exc}", file=sys.stderr)
                    self._send_json(HTTPStatus.CONFLICT, {"error": _FRIENDLY_INTEGRITY_ERROR})
                    return
                total = len(all_messages)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "messages": all_messages[-limit:],
                        "receipts": all_receipts[-limit:],
                        "total": total,
                    },
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            try:
                self._handle_post()
            except Exception:
                self._handle_unexpected_error()

        def _handle_post(self) -> None:
            if not self._check_host() or not self._check_origin():
                return

            path = self.path.split("?", 1)[0]
            if path != "/api/chat":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            active_session = self._authenticate_session()
            if active_session is None:
                return

            content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._send_json(
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    {"error": "Content-Type must be application/json."},
                )
                return

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
                return

            if content_length <= 0 or content_length > MAX_REQUEST_BODY_BYTES:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request size"})
                return

            try:
                raw_body = self.rfile.read(content_length)
                data = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
                return

            if not isinstance(data, dict) or not isinstance(data.get("message"), str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected JSON {\"message\": \"...\"}"})
                return

            user_message = data["message"]
            raw_msg_id = data.get("message_id")
            if raw_msg_id is not None:
                if not isinstance(raw_msg_id, str) or len(raw_msg_id.strip()) > 128:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid message_id"})
                    return
                clean_msg_id = raw_msg_id.strip() or None
            else:
                clean_msg_id = None

            api_error: str | None = None
            try:
                _ensure_session_ready(active_session)

                parsed_cmd = parse_command(user_message)
                if parsed_cmd is not None:
                    cmd_spec = commands.get_spec(parsed_cmd)
                    if cmd_spec is None or cmd_spec.read_only:
                        ro_ledger = SQLiteLedger(db_path)
                        try:
                            ro_engine = SkeinEngine(
                                cartridge,
                                ro_ledger,
                                narrator_seat=seat,
                                tool_registry=tools,
                            )
                            cmd_result = commands.dispatch(
                                user_message,
                                CommandContext(
                                    engine=ro_engine,
                                    session_id=active_session,
                                    seat=seat,
                                ),
                            )
                        finally:
                            ro_ledger.close()
                        if cmd_result is not None:
                            self._send_json(HTTPStatus.OK, {"reply": cmd_result.output})
                            return

                with _lock_for(active_session):
                    turn_seat = seat.for_turn() if hasattr(seat, "for_turn") else seat
                    ledger = SQLiteLedger(db_path)
                    try:
                        engine = SkeinEngine(
                            cartridge,
                            ledger,
                            narrator_seat=turn_seat,
                            tool_registry=tools,
                        )
                        cmd_result = commands.dispatch(
                            user_message,
                            CommandContext(engine=engine, session_id=active_session, seat=turn_seat),
                        )
                        if cmd_result is not None:
                            self._send_json(HTTPStatus.OK, {"reply": cmd_result.output})
                            return

                        use_long = active_session in long_next_sessions
                        if use_long:
                            long_next_sessions.discard(active_session)
                        prev_max_output_tokens = getattr(turn_seat, "max_output_tokens", None)
                        did_override_cap = False
                        if use_long and hasattr(turn_seat, "max_output_tokens"):
                            try:
                                turn_seat.max_output_tokens = long_output_tokens
                                did_override_cap = True
                            except (AttributeError, TypeError):
                                pass

                        try:
                            if hasattr(turn_seat, "last_error"):
                                try:
                                    turn_seat.last_error = None
                                except (AttributeError, TypeError):
                                    pass

                            if clean_msg_id is not None:
                                outcome = engine.run_turn(
                                    active_session,
                                    user_message,
                                    message_id=clean_msg_id,
                                )
                            else:
                                outcome = engine.run_turn(active_session, user_message)
                            # Only report api_error if the model actually ran this request
                            # (dedup resends and ingress errors never call the seat).
                            api_error = (
                                getattr(turn_seat, "last_error", None)
                                if outcome.viewport is not None
                                else None
                            )
                        finally:
                            if did_override_cap:
                                turn_seat.max_output_tokens = prev_max_output_tokens
                    finally:
                        ledger.close()
            except SkeinIntegrityError as exc:
                print(f"[integrity error] {exc}", file=sys.stderr)
                self._send_json(HTTPStatus.CONFLICT, {"error": _FRIENDLY_INTEGRITY_ERROR})
                return

            if outcome.verdict == "ingress_error":
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": outcome.emission})
                return

            if outcome.verdict == "model_error":
                error_body: dict[str, Any] = {"error": outcome.emission}
                if outcome.receipts:
                    error_body["receipts"] = list(outcome.receipts)
                self._send_json(HTTPStatus.BAD_GATEWAY, error_body)
                return

            response_body: dict[str, Any] = {"reply": outcome.emission}
            if api_error:
                response_body["error"] = api_error
            if outcome.receipts:
                response_body["receipts"] = list(outcome.receipts)
            self._send_json(HTTPStatus.OK, response_body)

    server = ThreadingHTTPServer((host, port), ChatHandler)
    server.token_cache = cache  # type: ignore[attr-defined]
    server.commands = commands  # type: ignore[attr-defined]
    return server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Skein local web chat")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument(
        "--model",
        default=None,
        help=f"OpenAI model name (overrides OPENAI_MODEL; default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--session",
        default=DEFAULT_SESSION,
        help=f"Opaque ledger session ID (default: {DEFAULT_SESSION})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"Path to SQLite ledger file (default: {DEFAULT_DB.name})",
    )
    parser.add_argument(
        "--require-auth",
        action="store_true",
        help="Refuse to start unless Firebase authentication (ALLOWED_EMAILS) is configured",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv(DEFAULT_ENV)
    args = parse_args(argv)
    cartridge = load_cartridge(DEFAULT_CARTRIDGE)
    tools = build_default_tool_registry(
        db_path=args.db,
        default_timezone=cartridge.timezone_name,
        session_id=args.session,
    )
    try:
        model_name = resolve_model_name(args.model)
        if check_model_allowed(model_name):
            print(f"Model override in use: {model_name} (MODEL_OVERRIDE).")
        check_tool_lines(cartridge, tools.list_tools())
        seat = OpenAINarratorSeat(
            model=args.model,
            allow_untagged_fallback=True,
            tool_registry=tools,
        )
        server = create_server(
            host=args.host,
            port=args.port,
            db_path=args.db,
            session_id=args.session,
            narrator_seat=seat,
            tool_registry=tools,
            require_auth=args.require_auth,
        )
    except (RuntimeError, ValueError, CartridgeValidationError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    url = f"http://localhost:{args.port}" if args.host in ("127.0.0.1", "localhost") else f"http://{args.host}:{args.port}"
    print(f"Personal Assistant web chat running at {url}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
