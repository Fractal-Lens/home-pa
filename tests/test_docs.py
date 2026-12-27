"""The repo's own pages stay true: their links work, and each folder's page names every file in it."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ("skein", "adapters", "cartridges", "tests", "web")
PAGES = [
    *(page for page in sorted(REPO_ROOT.glob("*.md")) if page.name != "CODEBASE_SNAPSHOT.md"),
    *(REPO_ROOT / folder / "README.md" for folder in FOLDERS),
]
FENCED = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\(([^)\s]+)\)")
PICTURE = re.compile(r'<img src="([^"]+)"')


def _anchor(heading: str) -> str:
    """The name GitHub gives a heading, for links like README.md#settings."""
    kept = "".join(ch for ch in heading.strip().lower() if ch.isalnum() or ch in " -_")
    return kept.replace(" ", "-")


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.relative_to(REPO_ROOT).as_posix())
def test_every_link_to_this_repo_works(page: Path) -> None:
    text = FENCED.sub("", page.read_text(encoding="utf-8"))
    for link in LINK.findall(text) + PICTURE.findall(text):
        if link.startswith(("https://", "http://", "mailto:")):
            continue
        path, _, section = link.partition("#")
        target = page.parent / path if path else page
        assert target.exists(), f"{page.name} links to {link}, which isn't there"
        if section:
            body = FENCED.sub("", target.read_text(encoding="utf-8"))
            headings = re.findall(r"^#+ (.+)$", body, re.MULTILINE)
            assert section in map(_anchor, headings), f"{page.name}: no section {link}"


@pytest.mark.parametrize("folder", FOLDERS)
def test_each_folder_page_names_every_file(folder: str) -> None:
    page = (REPO_ROOT / folder / "README.md").read_text(encoding="utf-8")
    names = {
        path.name
        for path in (REPO_ROOT / folder).iterdir()
        if not path.name.startswith((".", "__")) and path.name != "README.md"
    }
    missing = sorted(name for name in names if name not in page)
    assert not missing, f"add these to {folder}/README.md: {', '.join(missing)}"
