"""Locked tests for app.py — minimal local web chat server sharing SkeinEngine & SQLite."""

import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from app import create_server
from skein import SQLiteLedger, SkeinEngine, load_cartridge
from skein.viewport import Viewport


CARTRIDGE_PATH = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"


class _FakeNarrator:
    def __init__(self) -> None:
        self.last_error: str | None = None

    def narrate(self, viewport: Viewport) -> str:
        if b"coffee" in viewport.moving_half:
            return "Oat latte noted!"
        return "Hey! Good to see you here."


def _http_json(url: str, *, method: str = "GET", body: dict[str, object] | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_web_app_serves_clean_html_and_shares_sqlite_history(tmp_path: Path) -> None:
    db_path = tmp_path / "shared_pa.sqlite3"
    session_id = "sess_shared_web_cli"

    # Seed one prior turn directly via SkeinEngine (simulating prior py chat.py session).
    seed_ledger = SQLiteLedger(db_path)
    seed_engine = SkeinEngine(load_cartridge(CARTRIDGE_PATH), seed_ledger, narrator_seat=_FakeNarrator())
    seed_engine.run_turn(session_id, "Hi from PowerShell")
    seed_ledger.close()

    server = create_server(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        session_id=session_id,
        cartridge_path=CARTRIDGE_PATH,
        narrator_seat=_FakeNarrator(),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"

    try:
        # 1. GET / serves clean minimal HTML with no telemetry widgets.
        with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
        assert "Personal Assistant" in html
        assert "cached_tokens" not in html
        assert "frozen_fingerprint" not in html

        # 2. GET /api/history loads the turn committed earlier via CLI/engine.
        status, hist = _http_json(f"{base_url}/api/history")
        assert status == 200
        assert hist["messages"] == [
            {"role": "user", "text": "Hi from PowerShell"},
            {"role": "assistant", "text": "Hey! Good to see you here."},
        ]

        # 3. POST /api/chat runs through SkeinEngine, commits to SQLite, and returns only reply.
        status, reply = _http_json(
            f"{base_url}/api/chat",
            method="POST",
            body={"message": "I like oat coffee."},
        )
        assert status == 200
        assert reply["reply"] == "Oat latte noted!"
        assert "tokens" not in reply
        assert "frozen" not in reply

        # 4. Reloading /api/history reflects the newly persisted conversation.
        status, hist2 = _http_json(f"{base_url}/api/history")
        assert status == 200
        assert len(hist2["messages"]) == 4
        assert hist2["messages"][-2:] == [
            {"role": "user", "text": "I like oat coffee."},
            {"role": "assistant", "text": "Oat latte noted!"},
        ]

        # 5. Empty input returns HTTP 400 without advancing ledger.
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _http_json(f"{base_url}/api/chat", method="POST", body={"message": "   "})
        assert exc_info.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
