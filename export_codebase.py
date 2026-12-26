"""Writes the whole repo into one Markdown file, for a person or an AI model to review.

Run with:
    python export_codebase.py

The file is CODEBASE_SNAPSHOT.md. It starts with where it came from in Git (commit, branch,
whether anything was uncommitted, and the UTC export time). It leaves out secrets (.env and
.env.*, but not the .env.example template), databases (*.sqlite3, *.db), virtualenvs,
caches, build outputs, binary files, and the snapshot file itself.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = REPO_ROOT / "CODEBASE_SNAPSHOT.md"

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        "dist",
        "build",
        "node_modules",
        "backups",
    }
)

EXCLUDED_FILENAME_PATTERNS = (
    "*service-account*.json",
    "*-adminsdk-*.json",
    "*firebase-adminsdk*.json",
    "serviceaccountkey.json",
    "google-credentials*.json",
    "credentials*.json",
    "*.pem",
    "*.key",
    "*.sqlite3.bak",
)

EXCLUDED_EXTENSIONS = frozenset(
    {
        ".sqlite3",
        ".sqlite3-wal",
        ".sqlite3-shm",
        ".sqlite3.bak",
        ".sqlite",
        ".db",
        ".db-wal",
        ".db-shm",
        ".pem",
        ".key",
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".exe",
        ".bin",
        ".whl",
        ".zip",
        ".tar",
        ".gz",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".pdf",
    }
)

LANG_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".xml": "xml",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".js": "javascript",
    ".ts": "typescript",
    ".toml": "toml",
    ".md": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".sh": "bash",
    ".ps1": "powershell",
    ".txt": "text",
}

_BACKTICK_RUN_RE = re.compile(r"`+")
_LIVE_KEY_RE = re.compile(r"\bsk-(?:proj-|live-|svcacct-)?[A-Za-z0-9_-]{24,}\b")
_TAVILY_KEY_RE = re.compile(r"\btvly-(?:dev-|prod-)?[A-Za-z0-9_-]{20,}\b")
_PEM_HEADER_MARKER = "-" * 5 + "BEGIN"
_PEM_PRIVATE_KEY_RE = re.compile("-" * 5 + r"BEGIN [A-Z0-9 ]*PRIVATE KEY" + "-" * 5)
_PRIVATE_KEY_JSON_MARKER = '"' + 'private_' + 'key' + '"'
_SERVICE_ACCOUNT_JSON_RE = re.compile(r'"type"\s*:\s*"service_' + r'account"')


def _is_excluded_dir(name: str) -> bool:
    return name in EXCLUDED_DIRS or name.endswith(".egg-info")


def _is_excluded_file(path: Path, output_path: Path) -> bool:
    if path.resolve() == output_path.resolve():
        return True
    name_low = path.name.lower()
    if name_low == ".env.example":
        return False  # the settings template: names and defaults, no secrets
    if name_low == ".env" or name_low.startswith(".env."):
        return True
    for pat in EXCLUDED_FILENAME_PATTERNS:
        if fnmatch.fnmatch(name_low, pat):
            return True
    if path.suffix.lower() in EXCLUDED_EXTENSIONS:
        return True
    # Handle compound suffixes like .sqlite3-wal / .sqlite3.bak
    for ext in EXCLUDED_EXTENSIONS:
        if name_low.endswith(ext):
            return True
    return False


def _language_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in LANG_BY_EXT:
        return LANG_BY_EXT[ext]
    if path.name in (".gitignore", "LICENSE"):
        return "text"
    return "text"


def _safe_fence(content: str) -> str:
    longest = 0
    for match in _BACKTICK_RUN_RE.finditer(content):
        if len(match.group(0)) > longest:
            longest = len(match.group(0))
    return "`" * max(3, longest + 1)


def collect_files(root: Path, output_path: Path) -> list[Path]:
    """Collect all eligible text files under `root` in deterministic POSIX-path order."""
    collected: list[Path] = []

    def _walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir():
                if not _is_excluded_dir(entry.name):
                    _walk(entry)
                continue
            if not entry.is_file():
                continue
            if _is_excluded_file(entry, output_path):
                continue
            raw = entry.read_bytes()
            if b"\x00" in raw:
                continue
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            collected.append(entry)

    _walk(root)
    collected.sort(key=lambda p: p.relative_to(root).as_posix())
    return collected


def build_tree(root: Path, files: list[Path]) -> str:
    """Render a clean ASCII/Unicode directory tree of all included files."""
    tree: dict[str, object] = {}
    for file_path in files:
        parts = file_path.relative_to(root).parts
        cursor = tree
        for part in parts[:-1]:
            cursor = cursor.setdefault(part, {})  # type: ignore[assignment]
        cursor[parts[-1]] = None

    lines = [f"{root.name}/"]

    def _render(node: dict[str, object], prefix: str) -> None:
        # Directories first, then files, sorted alphabetically within each group.
        items = sorted(
            node.items(),
            key=lambda kv: (kv[1] is None, kv[0].lower()),
        )
        for idx, (name, child) in enumerate(items):
            is_last = idx == len(items) - 1
            connector = "└── " if is_last else "├── "
            if isinstance(child, dict):
                lines.append(f"{prefix}{connector}{name}/")
                extension = "    " if is_last else "│   "
                _render(child, prefix + extension)
            else:
                lines.append(f"{prefix}{connector}{name}")

    _render(tree, "")
    return "\n".join(lines)


def _run_git(root: Path, *args: str) -> str | None:
    """Run a read-only git command in `root`; return stdout on success, else None."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def get_provenance(root: Path) -> dict[str, Any]:
    """Read Git commit, branch, cleanliness, and current UTC timestamp for `root`.

    Never raises: missing git or failed commands fall back to "unknown" per field.
    """
    raw_commit = _run_git(root, "rev-parse", "HEAD")
    raw_short = _run_git(root, "rev-parse", "--short", "HEAD")
    raw_branch = _run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
    raw_status = _run_git(root, "status", "--porcelain")

    commit = raw_commit.strip() if raw_commit and raw_commit.strip() else "unknown"
    commit_short = raw_short.strip() if raw_short and raw_short.strip() else "unknown"
    branch = raw_branch.strip() if raw_branch and raw_branch.strip() else "unknown"

    clean: bool | str
    dirty_count: int | str
    if raw_status is None:
        clean = "unknown"
        dirty_count = "unknown"
    else:
        dirty_lines = [line for line in raw_status.splitlines() if line.strip()]
        dirty_count = len(dirty_lines)
        clean = dirty_count == 0

    exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return {
        "commit": commit,
        "commit_short": commit_short,
        "branch": branch,
        "clean": clean,
        "dirty_count": dirty_count,
        "exported_at": exported_at,
    }


def generate_snapshot(
    root: Path,
    output_path: Path,
    *,
    provenance: dict[str, Any] | None = None,
) -> tuple[int, Path]:
    """Generate the Markdown codebase snapshot and verify no live secrets leaked."""
    files = collect_files(root, output_path)
    tree_text = build_tree(root, files)
    prov = get_provenance(root) if provenance is None else provenance

    if prov["clean"] is True:
        working_tree_line = "- Working tree: clean"
    elif prov["clean"] is False:
        working_tree_line = (
            f"- Working tree: DIRTY, {prov['dirty_count']} uncommitted or untracked paths"
        )
    else:
        working_tree_line = "- Working tree: unknown"

    sections: list[str] = [
        f"# Codebase Snapshot — `{root.name}`",
        "",
        f"Included files: **{len(files)}**",
        "",
        "## Provenance",
        "",
        f"- Commit: `{prov['commit_short']}` (`{prov['commit']}`)",
        f"- Branch: `{prov['branch']}`",
        working_tree_line,
        f"- Exported: {prov['exported_at']}",
        "",
        "## Directory Tree",
        "",
        "```text",
        tree_text,
        "```",
        "",
        "---",
        "",
    ]

    for file_path in files:
        rel = file_path.relative_to(root).as_posix()
        content = file_path.read_text(encoding="utf-8")
        if _LIVE_KEY_RE.search(content) or _TAVILY_KEY_RE.search(content):
            raise RuntimeError(
                f"Refused to export: potential live API key detected inside {rel}"
            )
        if (
            _PEM_HEADER_MARKER in content
            or _PEM_PRIVATE_KEY_RE.search(content)
            or _PRIVATE_KEY_JSON_MARKER in content
            or _SERVICE_ACCOUNT_JSON_RE.search(content)
        ):
            raise RuntimeError(
                f"Refused to export: potential private key or service account material detected inside {rel}"
            )
        lang = _language_for(file_path)
        fence = _safe_fence(content)
        body = content if content.endswith("\n") else content + "\n"
        sections.append(f"## `{rel}`")
        sections.append("")
        sections.append(f"{fence}{lang}")
        sections.append(body.rstrip("\n"))
        sections.append(fence)
        sections.append("")

    snapshot_text = "\n".join(sections)
    output_path.write_text(snapshot_text, encoding="utf-8")
    return len(files), output_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export skein-harness codebase to Markdown")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output Markdown file path (default: {DEFAULT_OUTPUT.name})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    prov = get_provenance(REPO_ROOT)
    count, out_path = generate_snapshot(REPO_ROOT, args.output, provenance=prov)
    print(f"Exported {count} files to {out_path}")

    if prov["clean"] is True:
        tree_summary = "clean"
    elif prov["clean"] is False:
        tree_summary = f"DIRTY ({prov['dirty_count']} uncommitted or untracked paths)"
    else:
        tree_summary = "unknown"
    print(f"Provenance: {prov['branch']} @ {prov['commit_short']}, {tree_summary}")

    warnings: list[str] = []
    if prov["branch"] != "main":
        warnings.append(f"branch is {prov['branch']!r} (not 'main')")
    if prov["clean"] is False:
        warnings.append(
            f"working tree is DIRTY ({prov['dirty_count']} uncommitted or untracked paths)"
        )
    elif prov["clean"] is not True:
        warnings.append("working tree status is unknown")
    if warnings:
        print(f"WARNING: {'; '.join(warnings)}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
