"""How each command chooses its store TODAY, before `--root` exists (#535).

Every test here is GREEN on the code as it stands and must stay green after the
store choice moves behind one owner: the point of the move is that nothing a
caller sees changes unless it passes `--root`. A red test in this file means the
characterization is wrong or the behavior moved, never that the test should be
loosened.
"""

import io
import json
import subprocess
from pathlib import Path

import pytest

from scar.cli import main
from scar.store import init_scars


def _scar(sid: int, title: str, anchors: list[str]) -> str:
    anchor_lines = "".join(f"  - path: {a}\n" for a in anchors)
    return (
        f"---\nid: {sid}\ntype: deadend\ntitle: {title}\nseverity: medium\n"
        f"confidence: 0.7\ncreated: 2026-06-10\nauthors: [k]\nanchors:\n"
        f"{anchor_lines}evidence:\n  - commit: abc1234\nstatus: active\n---\n\nBody of {title}.\n")


def _store(root: Path, scars: list[tuple[int, str, list[str]]]) -> Path:
    """A repo-shaped folder with a .scars/ holding the given active scars."""
    root.mkdir(parents=True, exist_ok=True)
    (root / ".git").mkdir(exist_ok=True)
    init_scars(root)
    for sid, title, anchors in scars:
        (root / ".scars" / f"{sid:04d}-s{sid}.deadend.md").write_text(_scar(sid, title, anchors))
    return root


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Two stores, A and B, side by side, and a cwd inside neither."""
    a = _store(tmp_path / "A", [(1, "Scar in A", ["src/"])])
    b = _store(tmp_path / "B", [(1, "Scar in B", ["src/"])])
    work = tmp_path / "work"
    work.mkdir()
    (work / ".git").mkdir()
    monkeypatch.chdir(work)
    return type("World", (), {"a": a.resolve(), "b": b.resolve(), "work": work.resolve(),
                              "tmp": tmp_path.resolve()})


def _titles(capsys) -> list[str]:
    return [s["title"] for s in json.loads(capsys.readouterr().out)["scars"]]


# --- check: the first path argument chooses the store (cli.py:1727) ---

def test_check_order_selects_store(world, capsys):
    ax, by = str(world.a / "src" / "x.py"), str(world.b / "src" / "y.py")
    assert main(["check", ax, by, "--json"]) == 0
    assert _titles(capsys) == ["Scar in A"]
    assert main(["check", by, ax, "--json"]) == 0
    assert _titles(capsys) == ["Scar in B"]


def test_check_diff_uses_cwd_store(world, capsys, monkeypatch):
    """--diff never looks at the diff's paths to pick a store: the cwd does."""
    diff = "--- a/src/x.py\n+++ b/src/x.py\n@@ -0,0 +1 @@\n+print(1)\n"
    monkeypatch.chdir(world.b)
    assert main(["check", "--diff", diff, "--json"]) == 0
    assert _titles(capsys) == ["Scar in B"]
    monkeypatch.chdir(world.a)
    assert main(["check", "--diff", diff, "--json"]) == 0
    assert _titles(capsys) == ["Scar in A"]


def test_check_without_any_store_reports_it(world, capsys):
    assert main(["check", "src/x.py", "--json"]) == 1
    assert "no .scars/ directory found" in json.loads(capsys.readouterr().out)["error"]


def test_nested_store_without_root(world, capsys):
    """sub/.scars answers for sub/f.py: the nearest store wins, as it always has."""
    sub = _store(world.a / "sub", [(7, "Scar in sub", ["src/"])])
    assert main(["check", str(sub / "src" / "f.py"), "--json"]) == 0
    assert _titles(capsys) == ["Scar in sub"]
    assert main(["check", str(world.a / "src" / "f.py"), "--json"]) == 0
    assert _titles(capsys) == ["Scar in A"]


# --- why: the path argument chooses the store (cli.py:2515) ---

def test_why_start_path(world, capsys):
    assert main(["why", str(world.b / "src" / "x.py"), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["path"] == "src/x.py"
    assert [r["title"] for r in data["records"]] == ["Scar in B"]


# --- brief: always cwd, miss is a stderr line (cli.py:2468) ---

def test_brief_miss_stderr(world, capsys):
    assert main(["brief"]) == 1
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err == "no .scars/ directory found\n"


def test_brief_uses_cwd_not_paths(world, capsys, monkeypatch):
    monkeypatch.chdir(world.b)
    assert main(["brief"]) == 0
    out = capsys.readouterr().out
    assert "Scar in B" in out and "Scar in A" not in out


def _brief_golden(*entries: tuple[int, str]) -> str:
    lines = [f"Repo negative knowledge ({len(entries)} scar(s)), do not repeat these "
             "recorded mistakes:"]
    lines += [f"- [deadend #{i} | medium] {t}, Body of {t}." for i, t in entries]
    return "\n".join(lines) + "\n"


@pytest.fixture
def brief_repo(tmp_path, monkeypatch):
    root = _store(tmp_path / "R", [
        (1, "Equal anchor", ["src"]),
        (2, "Inside anchor", ["src/a.py"]),
        (3, "Elsewhere", ["docs/guide.md"]),
        (4, "Sibling prefix", ["srcx/a.py"]),
    ])
    monkeypatch.chdir(root)
    return root


@pytest.mark.parametrize("paths,expected", [
    # query is the anchor itself, or a directory above one (anchor inside it)
    (["src"], [(1, "Equal anchor"), (2, "Inside anchor")]),
    # query is a file under an anchor directory (anchor is an ancestor)
    (["src/a.py"], [(1, "Equal anchor"), (2, "Inside anchor")]),
    (["docs"], [(3, "Elsewhere")]),
    # "." covers everything; "src/" is "src" with the slash trimmed
    ([".", ], [(1, "Equal anchor"), (2, "Inside anchor"), (3, "Elsewhere"),
               (4, "Sibling prefix")]),
    (["src/"], [(1, "Equal anchor"), (2, "Inside anchor")]),
    (["nothing/here"], []),
])
def test_brief_golden(brief_repo, capsys, paths, expected):
    assert main(["brief", "--paths", *paths]) == 0
    assert capsys.readouterr().out == (_brief_golden(*expected) if expected else "")


# --- inject: path or cwd chooses the store; a miss is silent (cli.py:3643) ---

def test_inject_path_chooses_store(world, capsys):
    assert main(["inject", "--path", str(world.b / "src" / "x.py")]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Scar in B" in ctx and "Scar in A" not in ctx


def test_inject_silent_miss(world, capsys):
    assert main(["inject", "--path", str(world.work / "src" / "x.py")]) == 0
    cap = capsys.readouterr()
    assert cap.out == "" and cap.err == ""
    assert main(["inject", "--diff", "+++ b/src/x.py\n+x"]) == 0
    cap = capsys.readouterr()
    assert cap.out == "" and cap.err == ""


INJECT_GOLDEN = (
    '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": '
    '"Scar pre-edit check, negative knowledge anchored to code you are about to modify (1 match(es)). '
    'Honor these unless the user explicitly overrides; full records in .scars/.\\n\\n'
    '[deadend #1 | severity: medium | confidence: 0.7] Scar in A, path-only match; '
    'full record: `scar why` on the path"}}\n'
)


def test_inject_golden_output(world, capsys):
    assert main(["inject", "--path", str(world.a / "src" / "x.py")]) == 0
    assert capsys.readouterr().out == INJECT_GOLDEN


def test_hook_precheck_golden_output(world, capsys, monkeypatch):
    payload = {"tool_input": {"file_path": str(world.a / "src" / "x.py"), "new_string": "y"}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "precheck"]) == 0
    assert capsys.readouterr().out == INJECT_GOLDEN


# --- draft-check and the plain `_require_store(args)` commands use the cwd ---

def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)


def _revert_repo(path: Path) -> Path:
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "t@t.t")
    _git(path, "config", "user.name", "t")
    (path / "a.py").write_text("1")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "revert the auth change")
    return path


def test_draft_check_cwd_store(tmp_path, monkeypatch, capsys):
    bare = _revert_repo(tmp_path / "bare")
    monkeypatch.chdir(bare)
    assert main(["draft-check", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["triggered"] is True and data["reason"] == "no_store"
    stored = _revert_repo(tmp_path / "stored")
    init_scars(stored)
    monkeypatch.chdir(stored)
    assert main(["draft-check", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["triggered"] is True and "reason" not in data and "message" in data


def test_require_store_commands_use_cwd(world, capsys, monkeypatch):
    sub = world.a / "deep" / "er"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["active"] == 1
    assert main(["lint", "--json"]) in (0, 1)
    assert "error" not in json.loads(capsys.readouterr().out)
    assert main(["stats", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["repo"] == str(world.a)
    monkeypatch.chdir(world.work)
    assert main(["status", "--json"]) == 1
    assert "no .scars/ directory found" in json.loads(capsys.readouterr().out)["error"]
