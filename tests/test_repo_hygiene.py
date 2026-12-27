"""P49: no file Git tracks here looks like real settings, a database or a key, or holds a key.

It knows the kinds listed below and no others. The made-up keys are put together as the tests
run, so this file doesn't set the check off.
"""

from __future__ import annotations

from collections.abc import Iterator
import fnmatch
from pathlib import Path
import re
import shutil
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# Compared in lowercase, with the file's name alone.
UNWANTED_FILES = {
    "a settings file": (".env", ".env.*"),
    "a database": ("*.sqlite", "*.sqlite3", "*.sqlite3-*", "*.sqlite3.*", "*.db", "*.db-*"),
    "a key file": (
        "*.pem",
        "*.key",
        "*service-account*.json",
        "*serviceaccount*.json",
        "*adminsdk*.json",
        "*credentials*.json",
    ),
}
SETTINGS_TEMPLATE = ".env.example"

KEYS = {
    "an OpenAI key": rb"\bsk-(?:proj-|live-|svcacct-)?[A-Za-z0-9_-]{24,}",
    "a Google key": rb"\bAIza[A-Za-z0-9_-]{35}",
    "a GitHub token": rb"\b(?:gh[oprsu]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})",
    "a private key": rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\"private_key\"\s*:",
    "a service account": rb"\"type\"\s*:\s*\"service_account\"",
    "a session secret": rb"(?m)^[ \t#]*SESSION_SECRET[ \t]*=[ \t]*[\"']?[A-Za-z0-9+/_=-]{16,}",
}


def _unwanted(name: str, content: bytes) -> Iterator[str]:
    """What shouldn't be in the repo about one file. It never repeats the key itself."""
    low = name.rpartition("/")[2].lower()
    if low != SETTINGS_TEMPLATE:
        for kind, patterns in UNWANTED_FILES.items():
            if any(fnmatch.fnmatchcase(low, pattern) for pattern in patterns):
                yield f"{name} looks like {kind}"
    for kind, pattern in KEYS.items():
        if re.search(pattern, content):
            yield f"{name} holds what looks like {kind}"


def test_p49_no_key_settings_file_or_database_is_in_this_repo() -> None:
    if not (REPO_ROOT / ".git").exists() or shutil.which("git") is None:
        pytest.skip("this copy isn't a Git clone, so there's no list of its files")
    command = ["git", "ls-files", "-z"]
    listed = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, check=True).stdout
    names = [name for name in listed.decode("utf-8").split("\0") if name]
    assert "README.md" in names

    found: list[str] = []
    for name in names:
        file = REPO_ROOT / name
        found += _unwanted(name, file.read_bytes() if file.is_file() else b"")
    assert not found, "\n".join(found)


@pytest.mark.parametrize(
    ("kind", "content"),
    [
        ("an OpenAI key", "sk-" + "a1B2" * 8),
        ("an OpenAI key", "OPENAI_API_KEY=sk-proj-" + "a1B2" * 8),
        ("a Google key", "AIza" + "a1B2C" * 7),
        ("a GitHub token", "ghp_" + "a1B2" * 9),
        ("a GitHub token", "github_pat_" + "a1B2" * 10),
        ("a private key", "-" * 5 + "BEGIN RSA PRIVATE KEY" + "-" * 5),
        ("a private key", '{"private_' + 'key" : "..."}'),
        ("a service account", '{"type": "service_' + 'account"}'),
        ("a session secret", "HOST=x\nSESSION_SECRET=" + "a1B2" * 8),
    ],
)
def test_p49_every_kind_of_key_is_caught(kind: str, content: str) -> None:
    found = list(_unwanted("notes.txt", content.encode()))
    assert found == [f"notes.txt holds what looks like {kind}"]


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        (".env", "a settings file"),
        ("old/.env.production", "a settings file"),
        ("pa_chat.sqlite3", "a database"),
        ("pa_chat.sqlite3-wal", "a database"),
        ("backups/PA_CHAT.SQLITE3.BAK", "a database"),
        ("tls.pem", "a key file"),
        ("home-firebase-adminsdk-1.json", "a key file"),
        ("serviceAccountKey.json", "a key file"),
    ],
)
def test_p49_every_kind_of_file_is_caught(name: str, kind: str) -> None:
    assert list(_unwanted(name, b"")) == [f"{name} looks like {kind}"]


def test_p49_the_settings_template_is_fine_until_it_is_filled_in() -> None:
    assert not list(_unwanted(SETTINGS_TEMPLATE, b"OPENAI_API_KEY=sk-...\nSESSION_SECRET=\n"))
    filled = b"OPENAI_API_KEY=sk-" + b"a1B2" * 8 + b"\n# SESSION_SECRET=" + b"a1B2" * 8
    assert list(_unwanted(SETTINGS_TEMPLATE, filled)) == [
        ".env.example holds what looks like an OpenAI key",
        ".env.example holds what looks like a session secret",
    ]
