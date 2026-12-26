"""P18: a code snapshot shows the settings template, and never a file with real settings."""

from __future__ import annotations

from pathlib import Path

import pytest

import export_codebase


def test_p18_the_snapshot_includes_env_example_and_no_other_env_file(tmp_path: Path) -> None:
    for name in (".env", ".env.local", ".env.production", ".env.example.bak"):
        (tmp_path / name).write_text("SESSION_SECRET=a-real-secret\n", encoding="utf-8")
    template = tmp_path / ".env.example"
    template.write_text("SESSION_SECRET=\n", encoding="utf-8")
    snapshot = tmp_path / "SNAPSHOT.md"

    count, _ = export_codebase.generate_snapshot(tmp_path, snapshot)
    text = snapshot.read_text(encoding="utf-8")
    assert count == 1 and "## `.env.example`" in text
    assert "a-real-secret" not in text

    template.write_text("OPENAI_API_KEY=sk-" + "a" * 30 + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="API key"):
        export_codebase.generate_snapshot(tmp_path, snapshot)


def test_p18_no_file_here_looks_like_it_holds_a_key(tmp_path: Path) -> None:
    """One such file, even a test with a made-up key, would stop every snapshot of this repo."""
    count, _ = export_codebase.generate_snapshot(export_codebase.REPO_ROOT, tmp_path / "SNAPSHOT.md")
    assert count > 0
