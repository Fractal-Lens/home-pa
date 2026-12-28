"""Your own settings never reach a test. `conftest.py` keeps them out, and this checks that it does."""

from __future__ import annotations

import os
from pathlib import Path
import re

import app
import chat

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_every_test_starts_without_your_settings() -> None:
    template = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    names = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", template, re.MULTILINE))
    assert {"OPENAI_API_KEY", "SESSION_SECRET"} <= names
    assert sorted(names & set(os.environ)) == []
    for program in (app, chat):
        assert program.DEFAULT_ENV != REPO_ROOT / ".env"
        assert not program.DEFAULT_ENV.exists()
