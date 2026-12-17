"""The writer refuses exactly the line ends the file layer reads (#528 review).

A value parsed from a file must always be writable back. The reader itself is
the released one; only the writer is checked here.
"""
import subprocess

import pytest

from scar.cli import main
from scar.model import LineBreakInField, Scar, parse_scar_text
from scar.store import init_scars, read_scar, read_scar_text

# Characters a Unicode-aware `\s` or str.splitlines treats as whitespace or a
# break, but the parser does not treat as the end of a line.
INLINE = ["\x0b", "\x0c", "\x85", "\u2028", "\u2029"]
NAMES = {"\x0b": "VT", "\x0c": "FF", "\x85": "NEL", "\u2028": "U2028", "\u2029": "U2029",
         "\r": "CR", "\xa0": "NBSP"}


def _id(c):
    return NAMES.get(c, repr(c))


def _injects(c: str, path) -> bool:
    """Does reading a FILE start a new key at c? Asked of the real read path."""
    path.write_bytes(f"---\ntype: fence\ntitle: a{c}amends: 1\n---\n".encode())
    return parse_scar_text(read_scar_text(path)).amends is not None


def _refused(c: str) -> bool:
    scar = Scar(title=f"a{c}amends: 1", status="candidate", authors=["a"])
    try:
        scar.to_text()
    except LineBreakInField:
        return True
    return False


def test_the_writer_refuses_exactly_what_the_reader_splits_on(tmp_path):
    f = tmp_path / "s.md"
    disagree = [f"U+{i:04X}" for i in range(0x3100)
                if i not in range(0xD800, 0xE000) and _refused(chr(i)) != _injects(chr(i), f)]
    assert disagree == []


def test_the_newline_and_the_translated_cr_are_line_ends_for_both(tmp_path):
    f = tmp_path / "s.md"
    assert all(_injects(c, f) and _refused(c) for c in "\n\r")


# --- every file the reader accepts survives the commands that rewrite it -----

def _text(c: str, status: str = "active") -> str:
    return (f"---\nid: 1\ntype: fence\ntitle: A{c}B\nseverity: medium\n"
            f"created: 2026-01-01\nauthors: [\"a\"]\nanchors:\n  - path: src/a.py\n"
            f"evidence:\n  - note: n{c}m\nstatus: {status}\n---\n\nbody\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    return tmp_path


def _put(repo, c, status):
    f = repo / ".scars" / "0001-s.fence.md"
    f.write_text(_text(c, status), encoding="utf-8", newline="")
    return f


@pytest.mark.parametrize("c", INLINE, ids=_id)
@pytest.mark.parametrize(("status", "argv", "after"), [
    ("active", ["challenge", "1", "--reason", "r"], "challenged"),
    ("active", ["archive", "1", "--reason", "r"], "archived"),
    ("challenged", ["reactivate", "1", "--reason", "r"], "active"),
])
def test_commands_rewrite_a_file_holding_an_inline_separator(repo, c, status, argv, after, capsys):
    f = _put(repo, c, status)
    assert main(argv) == 0, capsys.readouterr().out
    scar = read_scar(f)
    assert scar.status == after
    assert scar.title == f"A{c}B"


@pytest.mark.parametrize("c", INLINE, ids=_id)
def test_fix_renames_rewrites_a_file_holding_an_inline_separator(tmp_path, monkeypatch, capsys, c):
    git = ["git", "-c", "user.email=t@t.t", "-c", "user.name=t"]

    def run(*a):
        subprocess.run([*git, *a], cwd=tmp_path, check=True)
    run("init", "-q")
    init_scars(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "old_home.py").write_text("x = 1\n")
    run("add", "-A")
    run("commit", "-q", "-m", "a")
    run("mv", "src/old_home.py", "src/new_home.py")
    run("commit", "-q", "-m", "b")
    f = tmp_path / ".scars" / "0009-renamed.deadend.md"
    f.write_text(_text(c).replace("src/a.py", "src/old_home.py").replace("id: 1", "id: 9"),
                 encoding="utf-8", newline="")
    run("add", "-A")
    run("commit", "-q", "-m", "c")
    monkeypatch.chdir(tmp_path)
    assert main(["orphan", "--fix-renames"]) == 0, capsys.readouterr().out
    scar = read_scar(f)
    assert scar.path_anchors == ["src/new_home.py"]
    assert scar.title == f"A{c}B"
