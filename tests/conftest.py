"""Keeps your own settings out of the tests.

The app reads its settings from the `.env` file in its folder and from your terminal. Without
this, a session secret or another model in there makes tests fail that have nothing wrong with
them. So every test starts with all the settings in `.env.example` cleared and no `.env` to read.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import re

import pytest

import app
import chat

HERE = Path(__file__).resolve().parent
TEMPLATE = (HERE.parent / ".env.example").read_text(encoding="utf-8")
SETTINGS = re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", TEMPLATE, re.MULTILINE)
NO_SUCH_FILE = HERE / "no-settings-here"


@pytest.fixture(autouse=True)
def _your_settings_stay_out() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for name in SETTINGS:
            patch.setenv(name, "")  # both lines, so a value a test leaves behind goes away too
            patch.delenv(name)
        for program in (app, chat):
            patch.setattr(program, "DEFAULT_ENV", NO_SUCH_FILE)
        yield
