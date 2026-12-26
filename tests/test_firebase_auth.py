"""Tests for Firebase 'Sign in with Google' allow-list and P5 HTTP security controls.

Verifies:
- Signed-out requests to /api/history and /api/chat are rejected (HTTP 401).
- Invalid/expired tokens are rejected (HTTP 401).
- Unverified emails and non-allow-listed Google accounts are rejected (HTTP 403).
- Allow-listed household accounts loaded strictly from config succeed (HTTP 200).
- /api/auth-config never exposes ALLOWED_EMAILS to callers.
- Foreign Host headers (HTTP 403), non-JSON Content-Type (HTTP 415), and
  unauthenticated public binds (0.0.0.0) are blocked cleanly.
"""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import threading
from typing import Any

import pytest

import app as web_app
from adapters.firebase_auth import (
    FirebaseAuthGuard,
    FirebaseWebConfig,
    TokenVerificationError,
)


REPO_ROOT = Path(__file__).resolve().parent.parent
CARTRIDGE_PATH = REPO_ROOT / "cartridges" / "pa_v1" / "blueprint.xml"


class _SpyNarrator:
    def __init__(self) -> None:
        self.calls = 0
        self.last_error: str | None = None

    def narrate(self, viewport):  # type: ignore[no-untyped-def]
        self.calls += 1
        return "Hello from your household PA!"


def _request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, Any]]:
    hdrs = {"Host": f"127.0.0.1:{port}"}
    if headers:
        hdrs.update(headers)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8")
    conn.close()
    return resp.status, json.loads(raw)


def test_firebase_google_allowlist_blocks_signed_out_and_non_allowed_accounts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Configure allow-list strictly via environment/config (never hardcoded in app code).
    monkeypatch.setenv("ALLOWED_EMAILS", "owner@household.example, partner@household.example")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-0123456789abcdef")
    monkeypatch.setenv("FIREBASE_WEB_API_KEY", "AIzaFakePublicWebKey")
    monkeypatch.setenv("FIREBASE_AUTH_DOMAIN", "skein-demo.firebaseapp.com")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "skein-demo")
    monkeypatch.setenv("FIREBASE_APP_ID", "1:123:web:abc")

    tokens: dict[str, dict[str, Any]] = {
        "tok_owner": {"uid": "uid_owner", "email": "Owner@Household.Example", "email_verified": True},
        "tok_partner": {"uid": "uid_partner", "email": "partner@household.example", "email_verified": True},
        "tok_stranger": {"uid": "uid_stranger", "email": "stranger@other.example", "email_verified": True},
        "tok_unverified": {"uid": "uid_unv", "email": "owner@household.example", "email_verified": False},
    }

    def fake_verifier(token: str) -> dict[str, Any]:
        if token not in tokens:
            raise TokenVerificationError("invalid token")
        return tokens[token]

    guard = FirebaseAuthGuard.from_env(token_verifier=fake_verifier)
    assert guard is not None
    assert guard.allowed_emails == frozenset({"owner@household.example", "partner@household.example"})

    spy = _SpyNarrator()
    db_path = tmp_path / "auth_pa.sqlite3"
    server = web_app.create_server(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        session_id="sess_auth_test_0123456789",
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=spy,
        auth_guard=guard,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port

    try:
        # 1. /api/auth-config exposes public Firebase config only—never the allow-list emails!
        st_cfg, cfg = _request(port, "GET", "/api/auth-config")
        assert st_cfg == 200
        assert cfg["auth_required"] is True
        assert cfg["firebase"]["projectId"] == "skein-demo"
        assert "owner@household.example" not in json.dumps(cfg)

        # 2. Signed-out requests to both /api/history and /api/chat are rejected (401).
        st_h_out, _ = _request(port, "GET", "/api/history")
        st_c_out, _ = _request(
            port,
            "POST",
            "/api/chat",
            headers={"Content-Type": "application/json"},
            body=b'{"message": "hello"}',
        )
        assert st_h_out == 401
        assert st_c_out == 401
        assert spy.calls == 0

        # 3. Bad/expired token is rejected (401).
        st_bad, _ = _request(
            port,
            "GET",
            "/api/history",
            headers={"Authorization": "Bearer expired_garbage"},
        )
        assert st_bad == 401

        # 4. Non-allowed Google account and unverified email are rejected (403) on both endpoints.
        for rejected_tok in ("tok_stranger", "tok_unverified"):
            st_h_rej, _ = _request(
                port,
                "GET",
                "/api/history",
                headers={"Authorization": f"Bearer {rejected_tok}"},
            )
            st_c_rej, _ = _request(
                port,
                "POST",
                "/api/chat",
                headers={
                    "Authorization": f"Bearer {rejected_tok}",
                    "Content-Type": "application/json",
                },
                body=b'{"message": "sneak in"}',
            )
            assert st_h_rej == 403
            assert st_c_rej == 403
        assert spy.calls == 0

        # 5. Both allow-listed household accounts succeed (200) and keep separate private histories.
        st_owner, body_owner = _request(
            port,
            "POST",
            "/api/chat",
            headers={
                "Authorization": "Bearer tok_owner",
                "Content-Type": "application/json",
            },
            body=b'{"message": "Hello from Owner"}',
        )
        assert st_owner == 200
        assert body_owner["reply"] == "Hello from your household PA!"
        assert spy.calls == 1

        st_owner_h, hist_owner = _request(
            port,
            "GET",
            "/api/history",
            headers={"Authorization": "Bearer tok_owner"},
        )
        assert st_owner_h == 200
        assert len(hist_owner["messages"]) == 2
        assert hist_owner["messages"][0]["text"] == "Hello from Owner"

        st_partner, hist_partner = _request(
            port,
            "GET",
            "/api/history",
            headers={"Authorization": "Bearer tok_partner"},
        )
        assert st_partner == 200
        assert hist_partner["messages"] == []

        st_partner_chat, _ = _request(
            port,
            "POST",
            "/api/chat",
            headers={
                "Authorization": "Bearer tok_partner",
                "Content-Type": "application/json",
            },
            body=b'{"message": "Hello from Partner"}',
        )
        assert st_partner_chat == 200

        st_partner_h2, hist_partner2 = _request(
            port,
            "GET",
            "/api/history",
            headers={"Authorization": "Bearer tok_partner"},
        )
        assert st_partner_h2 == 200
        assert len(hist_partner2["messages"]) == 2
        assert hist_partner2["messages"][0]["text"] == "Hello from Partner"
        assert "Hello from Owner" not in json.dumps(hist_partner2)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_public_bind_refuses_startup_without_allowlist_and_accepts_with_allowlist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)
    db_path = tmp_path / "pub_bind.sqlite3"

    with pytest.raises(ValueError, match="ALLOWED_EMAILS"):
        web_app.create_server(
            host="0.0.0.0",
            port=0,
            db_path=db_path,
            session_id="sess_pub_refuse_01234567",
            cartridge_path=CARTRIDGE_PATH,
            narrator_seat=_SpyNarrator(),
        )

    # With a configured allow-list + ALLOWED_HOSTS + SESSION_SECRET, public bind succeeds and enforces auth.
    monkeypatch.setenv("SESSION_SECRET", "test-pub-bind-secret-0123456789")
    guard = FirebaseAuthGuard(
        allowed_emails=["owner@household.example"],
        web_config=FirebaseWebConfig(api_key="k", auth_domain="d", project_id="p", app_id="a"),
        token_verifier=lambda tok: {"uid": "u1", "email": "owner@household.example", "email_verified": True},
    )
    server = web_app.create_server(
        host="0.0.0.0",
        port=0,
        db_path=db_path,
        session_id="sess_pub_allow_012345678",
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=_SpyNarrator(),
        auth_guard=guard,
        allowed_hosts=["pa.household.example"],
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Allowed configured host without token -> 401 (login enforced).
        st_unauth, _ = _request(
            server.server_port,
            "GET",
            "/api/history",
            headers={"Host": "pa.household.example"},
        )
        assert st_unauth == 401

        # Foreign host -> 403.
        st_foreign, _ = _request(
            server.server_port,
            "GET",
            "/api/history",
            headers={"Host": "evil.other.example", "Authorization": "Bearer any"},
        )
        assert st_foreign == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_p5_protections_remain_active_alongside_valid_google_login(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even with a valid allow-listed Google token, non-JSON and foreign Host are still blocked."""
    monkeypatch.setenv("SESSION_SECRET", "test-p5-auth-secret-0123456789")
    guard = FirebaseAuthGuard(
        allowed_emails=["owner@household.example", "partner@household.example"],
        web_config=FirebaseWebConfig(api_key="k", auth_domain="d", project_id="p", app_id="a"),
        token_verifier=lambda tok: {
            "uid": "uid_owner",
            "email": "owner@household.example",
            "email_verified": True,
        },
    )
    spy = _SpyNarrator()
    server = web_app.create_server(
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "p5_plus_auth.sqlite3",
        session_id="sess_p5_auth_0123456789",
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=spy,
        auth_guard=guard,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port

    try:
        # 1. Valid Google login + non-JSON Content-Type -> HTTP 415, zero model calls.
        st_ct, _ = _request(
            port,
            "POST",
            "/api/chat",
            headers={
                "Authorization": "Bearer valid_tok",
                "Content-Type": "text/plain",
            },
            body=b'{"message": "csrf"}',
        )
        assert st_ct == 415
        assert spy.calls == 0

        # 2. Valid Google login + foreign Host header -> HTTP 403, zero model calls.
        st_host, _ = _request(
            port,
            "POST",
            "/api/chat",
            headers={
                "Host": "evil.attacker.example",
                "Authorization": "Bearer valid_tok",
                "Content-Type": "application/json",
            },
            body=b'{"message": "rebind"}',
        )
        assert st_host == 403
        assert spy.calls == 0

        # 3. Valid Google login + allowed Host + application/json -> HTTP 200.
        st_ok, body_ok = _request(
            port,
            "POST",
            "/api/chat",
            headers={
                "Authorization": "Bearer valid_tok",
                "Content-Type": "application/json",
            },
            body=b'{"message": "Legit message"}',
        )
        assert st_ok == 200
        assert body_ok["reply"] == "Hello from your household PA!"
        assert spy.calls == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_allowlist_is_strictly_config_driven_with_no_hardcoded_emails_in_source() -> None:
    import re

    email_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    for rel in ("app.py", "adapters/firebase_auth.py", "web/index.html"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert email_re.findall(text) == [], f"Found hardcoded email in {rel}"


def test_origin_header_enforced_on_get_and_post(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)

    spy = _SpyNarrator()
    server = web_app.create_server(
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "origin_check.sqlite3",
        session_id="sess_origin_01234567890",
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=spy,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port

    try:
        for bad_origin in ("https://evil.attacker.example", "null", f"ftp://127.0.0.1:{port}", ""):
            st_g, body_g = _request(port, "GET", "/api/history", headers={"Origin": bad_origin})
            assert st_g == 403 and "origin" in body_g["error"].lower()

            st_p, body_p = _request(
                port,
                "POST",
                "/api/chat",
                headers={"Content-Type": "application/json", "Origin": bad_origin},
                body=b'{"message": "csrf"}',
            )
            assert st_p == 403 and "origin" in body_p["error"].lower()
        assert spy.calls == 0

        # Same-origin http://127.0.0.1:<port> succeeds cleanly on both GET and POST.
        good_origin = f"http://127.0.0.1:{port}"
        st_ok_g, _ = _request(port, "GET", "/api/history", headers={"Origin": good_origin})
        assert st_ok_g == 200
        st_ok_p, body_ok_p = _request(
            port,
            "POST",
            "/api/chat",
            headers={"Content-Type": "application/json", "Origin": good_origin},
            body=b'{"message": "legit"}',
        )
        assert st_ok_p == 200 and body_ok_p["reply"] == "Hello from your household PA!"
        assert spy.calls == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_require_auth_and_allowed_hosts_on_loopback_refuse_startup_without_allowlist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)
    db_path = tmp_path / "loopback_auth_guard.sqlite3"

    # 1. --require-auth / require_auth=True refuses loopback startup without ALLOWED_EMAILS.
    parsed_cli = web_app.parse_args(["--require-auth"])
    assert parsed_cli.require_auth is True
    with pytest.raises(ValueError, match="ALLOWED_EMAILS"):
        web_app.create_server(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            session_id="sess_req_auth_012345678",
            cartridge_path=CARTRIDGE_PATH,
            narrator_seat=_SpyNarrator(),
            require_auth=True,
        )

    # 2. Any non-empty ALLOWED_HOSTS on loopback (even behind Caddy) refuses startup without ALLOWED_EMAILS.
    monkeypatch.setenv("ALLOWED_HOSTS", "localhost")
    with pytest.raises(ValueError, match="ALLOWED_EMAILS"):
        web_app.create_server(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            session_id="sess_hosts_auth_0123456",
            cartridge_path=CARTRIDGE_PATH,
            narrator_seat=_SpyNarrator(),
        )


def test_verify_via_firebase_admin_passes_project_id_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    init_calls: list[dict[str, Any]] = []

    fake_admin = types.ModuleType("firebase_admin")
    fake_admin._apps = {}  # type: ignore[attr-defined]

    def _fake_init_app(credential=None, options=None, name="[DEFAULT]"):  # type: ignore[no-untyped-def]
        init_calls.append({"options": options})
        fake_admin._apps[name] = object()  # type: ignore[attr-defined]
        return fake_admin._apps[name]  # type: ignore[attr-defined]

    fake_auth = types.ModuleType("firebase_admin.auth")
    fake_auth.verify_id_token = lambda tok: {  # type: ignore[attr-defined]
        "uid": "u_admin_1",
        "email": "owner@household.example",
        "email_verified": True,
    }
    fake_admin.initialize_app = _fake_init_app  # type: ignore[attr-defined]
    fake_admin.auth = fake_auth  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "firebase_admin", fake_admin)
    monkeypatch.setitem(sys.modules, "firebase_admin.auth", fake_auth)

    guard = FirebaseAuthGuard(
        allowed_emails=["owner@household.example"],
        web_config=FirebaseWebConfig(
            api_key="k",
            auth_domain="demo.firebaseapp.com",
            project_id="my-proj-123",
            app_id="1:1:web:1",
        ),
    )
    res = guard.authenticate("Bearer valid-admin-token")
    assert res.ok is True
    assert res.email == "owner@household.example"
    assert init_calls == [{"options": {"projectId": "my-proj-123"}}]
