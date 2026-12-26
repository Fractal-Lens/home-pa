"""P49: nothing private is in this repo, in any version of any file.

private_names.py explains the guard. Most tests here plant made-up names in throwaway git
repos to show that it finds them. The last one checks this repo against the real list.
"""

from __future__ import annotations

from collections.abc import Sequence
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

import private_names
from private_names import PrivateNamesError, find_in_text, load_entries, parse_entries, scan_repo

LIST = """\
# Made up for these tests.
Examplia
Nobody Real

nobody@example.com
203.0.113.7
Žan
my-server
"""
ENTRIES = parse_entries(LIST)
TOWN, PERSON, EMAIL, ADDRESS, FRIEND, SERVER = 2, 3, 5, 6, 7, 8  # their lines in LIST


class Repo:
    """A throwaway git repo."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str, stdin: bytes = b"") -> str:
        command = ["git", *args]
        done = subprocess.run(command, cwd=self.folder, input=stdin, check=True, capture_output=True)
        return done.stdout.decode("utf-8").strip()

    def write(self, name: str, content: str | bytes) -> None:
        file = self.folder / name
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)

    def commit(self, message: str = "change", *more: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, *more)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    """An empty repo, cut off from the user's git settings and from any repo around it."""
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    settings = tmp_path / "gitconfig"
    settings.write_text("[user]\nname = person1\nemail = person1@example.com\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    for name in (private_names.LIST_FILE_ENV, private_names.LIST_TEXT_ENV):
        monkeypatch.delenv(name, raising=False)
    return Repo(tmp_path / "repo")


@pytest.fixture
def list_file(tmp_path: Path) -> Path:
    file = tmp_path / "list.txt"
    file.write_text(LIST, encoding="utf-8")
    return file


def places(repo: Repo) -> list[tuple[str, int]]:
    """Scan the repo and return what was found, with every git ID written as `ID`."""
    findings = scan_repo(repo.folder, ENTRIES).findings
    return sorted((re.sub(r"\b[0-9a-f]{9}\b", "ID", found.place), found.entry_number) for found in findings)


def test_p49a_the_guard_finds_a_name_in_every_kind_of_file(repo: Repo) -> None:
    repo.write("clean.txt", "Nothing here.\n")
    repo.write("text.txt", "One.\nTwo, in Examplia.\n")
    repo.write("powershell.txt", "One.\r\nAsk Žan.\r\n".encode("utf-16"))
    repo.write("other_order.txt", "One.\nAsk Žan.\n".encode("utf-16-be"))
    repo.write("old_windows.txt", "Ask Žan.\n".encode("cp1252"))
    repo.write("photo.jpg", b"\xff\xd8\xff\xe1Exif\x00\x00\x9b\x01Zan\x00\x05\xff")
    repo.write("shortcut.bin", b"L\x00\x00" + "Nobody Real".encode("utf-16-le") + b"\xff\xfe\x00")
    repo.write("examplia.txt", "Ask Nobody Real.\n")
    repo.commit()

    in_files = [
        ("text.txt{}, line 2", TOWN),
        ("powershell.txt{}", FRIEND),
        ("other_order.txt{}", FRIEND),
        ("old_windows.txt{}", FRIEND),
        ("photo.jpg{}", FRIEND),
        ("shortcut.bin{}", PERSON),
        ("a file with an entry in its name{}, line 1", PERSON),
    ]
    assert places(repo) == sorted(
        [
            *((place.format(""), entry) for place, entry in in_files),
            *((place.format(" in version ID"), entry) for place, entry in in_files),
            ("the name of a tracked file", TOWN),
            ("a file name in the history", TOWN),
        ]
    )


def test_p49a_the_guard_looks_everywhere_a_push_can_reach(repo: Repo) -> None:
    repo.write("cleaned.txt", "Two, in Examplia.\n")
    repo.write("examplia.txt", "Its name is the problem.\n")
    repo.write("nobody/real.txt", "So is its folder's.\n")
    repo.commit()
    repo.write("cleaned.txt", "Two, in place1.\n")
    repo.git("mv", "examplia.txt", "renamed.txt")
    repo.git("rm", "-q", "nobody/real.txt")
    repo.commit("Ask Nobody Real")
    repo.commit("a commit", "--author", "person1 <nobody@example.com>")
    repo.git("tag", "-a", "v1", "-m", "Sent to 203.0.113.7")
    repo.git("branch", "examplia-work")
    repo.write("staged.txt", "Ask Nobody Real.\n")
    repo.git("add", "staged.txt")
    repo.write("staged.txt", "Mail nobody@example.com\n")

    assert places(repo) == sorted(
        [
            ("cleaned.txt in version ID, line 1", TOWN),
            ("a file name in the history", TOWN),
            ("a file name in the history", PERSON),
            ("commit ID, in its message or its names", PERSON),
            ("commit ID, in its message or its names", EMAIL),
            ("tag ID, in its message or its names", ADDRESS),
            ("the name of a branch or tag", TOWN),
            ("staged.txt in version ID, line 1", PERSON),
            ("staged.txt, line 1", EMAIL),
        ]
    )


def between_markers(kind: str, text: str) -> str:
    dashes = "-" * 5  # typed out, the snapshot exporter would take these for a private key's
    return f"{dashes}BEGIN {kind}{dashes}\n{text}\n{dashes}END {kind}{dashes}"


def test_p49a_ids_and_signatures_are_random_letters_not_names(repo: Repo) -> None:
    repo.commit()
    tree = repo.git("write-tree")
    person = "person1 <person1@example.com> 1700000000 +0000"
    letters = "iQEzBAABCAAdFiEE/Zan/9k2b7Qw3xR5tY8uI0oP1aS4dF6gH7jK8lZ9xC0vB2n="
    signature = between_markers("PGP SIGNATURE", f"Comment: Nobody Real\n{letters}\n=a1B2")
    signature = signature.replace("\n", "\n ")  # the way a commit's header holds more lines
    signed = f"""\
tree {tree}
author {person}
committer {person}
gpgsig {signature}

Mail nobody@example.com
"""
    commit = repo.git("hash-object", "-w", "-t", "commit", "--stdin", stdin=signed.encode("utf-8"))
    repo.git("update-ref", "refs/heads/main", commit)

    in_commit = "commit ID, in its message or its names"
    assert places(repo) == [(in_commit, PERSON), (in_commit, EMAIL)]
    assert scan_repo(repo.folder, parse_entries(tree)).findings == ()


@pytest.mark.parametrize(
    "message",
    [
        between_markers("NOTE", "Ask Nobody Real"),
        between_markers("NOTE", "see/docs/about/the/people/in/the/house/nobody/real"),
        between_markers("PGP SIGNATURE", "Ask Nobody Real"),
        between_markers("PGP SIGNATURE", "NobodyReal"),
        "It starts with " + between_markers("PGP SIGNATURE", "so says Nobody Real"),
    ],
)
def test_p49a_a_typed_signature_hides_nothing(repo: Repo, message: str) -> None:
    repo.commit(message)
    assert places(repo) == [("commit ID, in its message or its names", PERSON)]


@pytest.mark.parametrize(
    ("text", "entry"),
    [
        ("I live in Examplia.", TOWN),
        ("EXAMPLIA'S", TOWN),
        ("both Examplias", TOWN),
        ("examplia_list, 2", TOWN),
        ("exampliaList", TOWN),
        ("myExamplia", TOWN),
        ("HTTPExamplia", TOWN),
        ("examplia2", TOWN),
        ("東京Examplia東京", TOWN),
        (r'"one\nexamplia"', TOWN),
        ("github.com%2Fexamplia", TOWN),
        ("?next=github.com%252Fexamplia", TOWN),
        ("# Nobody\n# Real", PERSON),
        ("nobody-real", PERSON),
        ("NobodyReal", PERSON),
        ("nobody/real.txt", PERSON),
        (r"C:\dev\nobody\real.txt", PERSON),
        (r"Nobody\nReal", PERSON),
        ("Nobody%20Real", PERSON),
        ("Nobody&nbsp;Real", PERSON),
        ("?to=nobody%40example.com", EMAIL),
        ("http://203.0.113.7/", ADDRESS),
        ("203-0-113-7.sslip.io", ADDRESS),
        ("ŽAN", FRIEND),
        ("Z\u030can", FRIEND),
        ("zan", FRIEND),
        (r'{"name": "\u017dan"}', FRIEND),
        ("%C5%BDan", FRIEND),
        ("my_server", SERVER),
        ("myServer", SERVER),
        ("my server", SERVER),
    ],
)
def test_p49b_a_name_is_found_however_it_is_written(text: str, entry: int) -> None:
    assert [found.number for _, found in find_in_text(text, ENTRIES)] == [entry]


def test_p49b_an_accent_can_be_typed_either_way_in_the_list_too() -> None:
    typed_in_two_parts = parse_entries("Z\u030can")
    for text in ("Žan", "Z\u030can", "Zan"):
        assert list(find_in_text(text, typed_in_two_parts)) == [(1, typed_in_two_parts[0])]


@pytest.mark.parametrize(
    "text",
    [
        "Examplians",
        "counterexamplia",
        "Nobody is Real",
        "somenobody@example.com",
        "nobody@example.community",
        "203.0.113.70",
        "1203.0.113.7",
        "20301137",
        "Zander",
    ],
)
def test_p49b_a_longer_word_is_not_the_name(text: str) -> None:
    assert list(find_in_text(text, ENTRIES)) == []


def test_p49b_a_time_zone_id_is_public_but_its_city_alone_is_not() -> None:
    city = parse_entries("Denver")
    for text in ("<timezone>America/Denver</timezone>", "zoneinfo/America/Denver", "?tz=America%2FDenver"):
        assert list(find_in_text(text, city)) == []
    assert list(find_in_text("America/Denver\nDenver", city)) == [(2, city[0])]
    assert list(find_in_text("one%0Atwo\nplace1%2FDenver", city)) == [(2, city[0])]


def test_p49c_the_guard_never_prints_an_entry(
    repo: Repo, list_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run() -> tuple[int, str]:
        code = private_names.main([str(repo.folder)])
        output = capsys.readouterr()
        shown = output.out + output.err
        for secret in ("examplia", "nobody", "203.0.113.7", str(repo.folder.parent).casefold()):
            assert secret not in shown.casefold()
        return code, shown

    code, shown = run()
    assert code == 2 and "PRIVATE_NAMES_FILE" in shown, "without a list it can't check anything"

    monkeypatch.setenv("PRIVATE_NAMES_FILE", str(list_file))
    repo.write("clean.txt", "Nothing here.\n")
    repo.commit()
    assert run() == (
        0,
        "Checked for 6 private entries (files: 1, file versions: 1, commits: 1, tag messages: 0).\n"
        "Clean: none of them is here.\n",
    )

    repo.write("examplia.txt", "Nobody Real lives in Examplia.\n")
    repo.commit("Ask Nobody Real")
    code, shown = run()
    assert code == 1 and "a file with an entry in its name, line 1: line 3 of the list" in shown

    monkeypatch.delenv("PRIVATE_NAMES_FILE")
    monkeypatch.setenv("PRIVATE_NAMES", LIST)
    code, shown = run()
    assert code == 1 and "Found 7." in shown
    assert "line" not in shown, "CI logs are public, so they don't say where to look"


def test_p49c_an_error_never_prints_a_folder(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PRIVATE_NAMES", LIST)
    repo.write("locked.txt", "Nothing here.\n")
    repo.commit()

    def refuse(file: Path) -> bytes:
        raise PermissionError(13, "Permission denied", str(file))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refuse)
        assert private_names.main([str(repo.folder)]) == 2
    assert capsys.readouterr().err == "Error: locked.txt can't be read (PermissionError).\n"

    def crash(root: Path, entries: Sequence[private_names.Entry]) -> None:
        raise RuntimeError(f"{root}: {LIST}")

    monkeypatch.setattr(private_names, "scan_repo", crash)
    assert private_names.main([str(repo.folder)]) == 2
    assert capsys.readouterr().err == "Error: the check broke off (RuntimeError).\n"


def test_p49c_a_file_name_the_terminal_cannot_show_is_no_crash(repo: Repo, list_file: Path) -> None:
    repo.write("東京.txt", "Ask Nobody Real.\n")
    repo.commit()
    command = [sys.executable, private_names.__file__, str(repo.folder)]
    env = {**os.environ, "PRIVATE_NAMES_FILE": str(list_file), "PYTHONIOENCODING": "cp1252"}
    done = subprocess.run(command, env=env, capture_output=True)
    assert (done.returncode, done.stderr) == (1, b"")
    assert rb"- \u6771\u4eac.txt, line 1: line 3 of the list" in done.stdout


def test_p49d_a_broken_list_is_an_error_not_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PRIVATE_NAMES", raising=False)
    monkeypatch.setenv("PRIVATE_NAMES_FILE", str(tmp_path / "missing.txt"))
    with pytest.raises(PrivateNamesError, match=r"PRIVATE_NAMES_FILE can't be read \(FileNotFoundError\)"):
        load_entries()
    with pytest.raises(PrivateNamesError, match="Line 2 of the private list is too short") as caught:
        parse_entries("Examplia\nz. q.\n")
    assert "q" not in str(caught.value).replace("line", "")
    for empty in ("", "\n\n", "# only a note\n"):
        with pytest.raises(PrivateNamesError, match="no entries"):
            parse_entries(empty)

    # Notepad may add a byte-order mark and Windows line endings.
    file = tmp_path / "list.txt"
    file.write_bytes(b"\xef\xbb\xbf# a note\r\nExamplia\r\n\r\n  Nobody Real  \r\n")
    monkeypatch.setenv("PRIVATE_NAMES_FILE", str(file))
    monkeypatch.setenv("PRIVATE_NAMES", "the file wins")
    entries = load_entries()
    assert entries is not None
    assert [(entry.number, entry.text) for entry in entries] == [(2, "Examplia"), (4, "Nobody Real")]
    assert "Examplia" not in repr(entries)


def test_p49d_part_of_a_history_is_an_error_not_a_pass(repo: Repo, tmp_path: Path) -> None:
    repo.commit("one")
    repo.commit("two")
    repo.git("clone", "-q", "--no-local", "--depth", "1", ".", "../part")
    with pytest.raises(PrivateNamesError, match="only part of the history"):
        scan_repo(tmp_path / "part", ENTRIES)
    with pytest.raises(PrivateNamesError, match="git rev-parse failed there"):
        scan_repo(tmp_path, ENTRIES)


def test_p49e_this_repo_holds_nothing_on_the_private_list() -> None:
    if not any(os.environ.get(name, "").strip() for name in ("PRIVATE_NAMES_FILE", "PRIVATE_NAMES")):
        pytest.skip("no private list is set, which is normal for everyone but the maintainer")
    # It runs as its own program, so a crash can't show the list in pytest's output.
    done = subprocess.run([sys.executable, private_names.__file__], capture_output=True, text=True)
    if done.returncode != 0:
        pytest.fail(done.stdout + done.stderr, pytrace=False)
