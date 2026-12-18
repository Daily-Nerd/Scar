"""`scar --root DIR <command>` pins the store (#535).

With a root the answer comes from `<root>/.scars` and from nowhere else: no walk
upward, no look at the cwd, no answer for a path that resolves outside the root.
Without a root nothing changes (tests/test_root_characterization.py).
"""

import argparse
import json
import os

import pytest

from scar import cli
from scar.cli import main
from scar.store import ScarStore
from test_channel_no_store import _leaves
from test_root_characterization import _scar, _store


@pytest.fixture
def world(tmp_path, monkeypatch):
    a = _store(tmp_path / "A", [(1, "Scar in A", ["src/", "sub/"])])
    b = _store(tmp_path / "B", [(1, "Scar in B", ["src/"])])
    work = _store(tmp_path / "work", [(9, "Scar in work", ["src/"])])
    monkeypatch.chdir(work)
    return type("World", (), {"a": a.resolve(), "b": b.resolve(), "work": work.resolve(),
                              "tmp": tmp_path.resolve()})


def run(capsys, *argv):
    rc = main(list(argv))
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def titles(out: str) -> list[str]:
    return [s["title"] for s in json.loads(out)["scars"]]


def refusal(out: str) -> str:
    data = json.loads(out)
    assert list(data) == ["error"]
    return data["error"]


# --- REQ-1..3: pin, never search, bad root ---

def test_root_pins_over_cwd(world, capsys):
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "src/x.py", "--json")
    assert rc == 0 and titles(out) == ["Scar in A"]


def test_root_never_walks_up(world, capsys):
    inner = world.a / "inner"
    inner.mkdir()
    rc, out, _ = run(capsys, "--root", str(inner), "check", "x.py", "--json")
    assert rc == 1
    assert refusal(out) == (f"no .scars/ directory at {inner} "
                            "(--root pins the store and never searches)")


@pytest.mark.parametrize("kind", ["file", "missing", "empty"])
def test_bad_root_refused(world, capsys, kind):
    p = world.tmp / "bad"
    if kind == "file":
        p.write_text("x")
    elif kind == "empty":
        p.mkdir()
    rc, out, _ = run(capsys, "--root", str(p), "check", "x.py", "--json")
    assert rc == 1
    assert refusal(out).startswith(f"no .scars/ directory at {p}")


# --- REQ-10: placement ---

@pytest.mark.parametrize("argv", [
    ["check", "--root", "X", "a"],
    ["check", "a", "--root=X"],
    ["status", "--root", "X"],
])
def test_misplaced_root_exit2(world, argv):
    with pytest.raises(SystemExit) as e:
        main(argv)
    assert e.value.code == 2


# --- REQ-4..8: containment ---

def test_contain_dotdot(world, capsys):
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "../B/src/y.py", "--json")
    assert rc == 1
    msg = refusal(out)
    assert f"outside --root {world.a}" in msg and "../B/src/y.py" in msg


def test_contain_absolute_foreign(world, capsys):
    rc, out, _ = run(capsys, "--root", str(world.a), "check",
                     str(world.b / "src" / "y.py"), "--json")
    assert rc == 1 and "outside --root" in refusal(out)


@pytest.mark.parametrize("spelling", ["relative", "absolute"])
def test_contain_symlink_out(world, capsys, spelling):
    os.symlink(world.b, world.a / "link")
    raw = "link/src/y.py" if spelling == "relative" else str(world.a / "link" / "src" / "y.py")
    rc, out, _ = run(capsys, "--root", str(world.a), "check", raw, "--json")
    assert rc == 1
    msg = refusal(out)
    assert "outside --root" in msg and str(world.b / "src" / "y.py") in msg
    assert "Scar in B" not in out


def test_diff_target_outside_refused(world, capsys):
    diff = "--- a/x\n+++ b/../x\n@@ -0,0 +1 @@\n+print(1)\n"
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "--diff", diff, "--json")
    assert rc == 1 and "outside --root" in refusal(out)


def test_diff_file_location_unguarded(world, capsys):
    """Only the paths INSIDE the diff are guarded, not where the diff file lives."""
    diff_file = world.tmp / "elsewhere.diff"
    diff_file.write_text("--- a/src/x.py\n+++ b/src/x.py\n@@ -0,0 +1 @@\n+print(1)\n")
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "--diff", str(diff_file), "--json")
    assert rc == 0 and titles(out) == ["Scar in A"]


def test_order_independent_refusal(world, capsys):
    inside, outside = "src/y.py", str(world.b / "src" / "x.py")
    first = run(capsys, "--root", str(world.a), "check", outside, inside, "--json")
    second = run(capsys, "--root", str(world.a), "check", inside, outside, "--json")
    assert first[0] == second[0] == 1
    assert refusal(first[1]) == refusal(second[1])


def test_relative_joined_to_root(world, capsys):
    """The cwd is `work`; a relative path means a path under the root."""
    rc, out, _ = run(capsys, "--root", str(world.a), "why", "src/x.py", "--json")
    assert rc == 0
    data = json.loads(out)
    assert data["path"] == "src/x.py"
    assert [r["title"] for r in data["records"]] == ["Scar in A"]


def test_symlinked_root_ok(world, capsys):
    link = world.tmp / "rootlink"
    os.symlink(world.a, link)
    rc, out, _ = run(capsys, "--root", str(link), "check", str(link / "src" / "x.py"), "--json")
    assert rc == 0 and titles(out) == ["Scar in A"]
    rc, out, _ = run(capsys, "--root", str(link), "check", "src/x.py", "--json")
    assert rc == 0 and titles(out) == ["Scar in A"]


# --- REQ-9: a nested store is not consulted under --root ---

def test_nested_store_pinned(world, capsys):
    _store(world.a / "sub", [(7, "Scar in sub", ["src/"])])
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "sub/src/f.py", "--json")
    assert rc == 0 and titles(out) == ["Scar in A"]


# --- REQ-12: stats with a repository selection ---

@pytest.mark.parametrize("flag", [["--repo", "X"], ["--all-repos"]])
def test_stats_root_with_repo_refused(world, capsys, flag):
    msg = "--root pins one store; --repo/--all-repos select repositories from the log"
    rc, out, err = run(capsys, "--root", str(world.a), "stats", *flag)
    assert rc == 1 and out == "" and msg in err
    rc, out, _ = run(capsys, "--root", str(world.a), "stats", *flag, "--json")
    assert rc == 1 and refusal(out) == msg


# --- REQ-19/20: how a refusal is said ---

def test_refusal_json_shape(world, capsys):
    rc, out, err = run(capsys, "--root", str(world.tmp / "nope"), "status", "--json")
    assert rc == 1 and err == "" and list(json.loads(out)) == ["error"]


def test_refusal_path_is_not_markup(world, capsys):
    weird = world.tmp / "[bold]x[/bold]"
    rc, out, _ = run(capsys, "--root", str(weird), "check", "x.py")
    assert rc == 1
    assert f"no .scars/ directory at {weird} " in out


def test_brief_and_inject_refuse_on_stderr(world, capsys):
    for argv in (["brief"], ["inject", "--path", "src/x.py"]):
        rc, out, err = run(capsys, "--root", str(world.tmp / "nope"), *argv)
        assert rc == 1 and out == ""
        assert err.startswith(f"no .scars/ directory at {world.tmp / 'nope'} ")
    rc, out, err = run(capsys, "--root", str(world.a), "brief", "--paths", "../B")
    assert rc == 1 and out == "" and "outside --root" in err
    rc, out, err = run(capsys, "--root", str(world.a), "inject", "--path",
                       str(world.b / "src" / "y.py"))
    assert rc == 1 and out == "" and "outside --root" in err


def test_brief_and_inject_answer_from_the_root(world, capsys):
    rc, out, _ = run(capsys, "--root", str(world.a), "brief")
    assert rc == 0 and "Scar in A" in out and "Scar in work" not in out
    rc, out, _ = run(capsys, "--root", str(world.a), "inject", "--path", "src/x.py")
    assert rc == 0
    ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "Scar in A" in ctx and "Scar in work" not in ctx


def test_no_new_json_keys(world, capsys):
    plain = json.loads(run(capsys, "check", "src/x.py", "--json")[1])
    pinned = json.loads(run(capsys, "--root", str(world.work), "check", "src/x.py", "--json")[1])
    assert set(plain) == set(pinned) == {"paths", "scars", "path"}
    plain = json.loads(run(capsys, "status", "--json")[1])
    pinned = json.loads(run(capsys, "--root", str(world.work), "status", "--json")[1])
    assert set(plain) == set(pinned)


# --- REQ-11: the capability gate, walked from the registry ---

NOT_ROOT_OK = {"init", "harvest", "hook", "skill", "agent", "mcp", "cascade-hook",
               "draft-check"}


def _required_argv(parser):
    """The smallest argv that parses: ints are `1`, every other value `x.py`."""
    argv = []
    for a in parser._actions:
        if isinstance(a, (argparse._HelpAction, argparse._VersionAction)):
            continue
        if not a.option_strings:
            if a.choices:
                argv.append(next(iter(a.choices)))
            elif a.nargs != "?":
                argv.append("1" if a.type is int else "x.py")
        elif a.required:
            argv += [a.option_strings[0], "1" if a.type is int else "x"]
    return argv


def _leaf_invocations():
    out = []
    for path, p in _leaves(cli.build_parser()):
        argv = list(path) + _required_argv(p)
        out.append((path, bool(p.get_default("root_ok")), argv))
    return out


LEAVES = _leaf_invocations()


def test_registry_declares_exactly_the_commands_that_cannot_honor_root():
    refusing = {path[0] for path, ok, _ in LEAVES if not ok}
    assert refusing == NOT_ROOT_OK


@pytest.mark.parametrize("argv", [a for p, ok, a in LEAVES if not ok],
                         ids=lambda a: " ".join(a))
def test_non_root_ok_commands_exit2(world, argv):
    with pytest.raises(SystemExit) as e:
        main(["--root", str(world.a), *argv])
    assert e.value.code == 2


@pytest.mark.parametrize("argv", [a for p, ok, a in LEAVES if ok],
                         ids=lambda a: " ".join(a))
def test_registry_walk_root_ok_answers_from_root(world, argv, monkeypatch):
    """With the cwd inside another store, a root_ok leaf still asks the pinned
    store and never goes looking."""
    pinned_calls = []
    real = ScarStore.pinned

    def spy(cls, root):
        pinned_calls.append(root)
        return real(root)

    def forbidden(cls, start):
        raise AssertionError(f"discover({start}) under --root")

    monkeypatch.setattr(ScarStore, "pinned", classmethod(spy))
    monkeypatch.setattr(ScarStore, "discover", classmethod(forbidden))
    try:
        main(["--root", str(world.a), *argv])
    except SystemExit as exc:
        assert exc.code != 2, f"{argv} refused --root"
    assert pinned_calls, f"{argv} never asked the pinned store"


def test_parser_has_root_on_the_top_level_only():
    parser = cli.build_parser()
    top = {s for a in parser._actions for s in a.option_strings}
    assert "--root" in top
    for _path, p in _leaves(parser):
        assert all("--root" not in a.option_strings for a in p._actions
                   if isinstance(a, argparse.Action))


def test_scar_helper_still_importable():
    assert "Scar in A" in _scar(1, "Scar in A", ["src/"])


# --- ruling: inject --diff targets go through the same containment owner ---

def test_inject_diff_target_outside_refused(world, capsys):
    diff = "--- a/x\n+++ b/../x\n@@ -0,0 +1 @@\n+print(1)\n"
    rc, out, err = run(capsys, "--root", str(world.a), "inject", "--diff", diff)
    assert rc == 1 and out == "" and "outside --root" in err


def test_inject_diff_target_inside_answers(world, capsys):
    diff = "--- a/src/x.py\n+++ b/src/x.py\n@@ -0,0 +1 @@\n+print(1)\n"
    rc, out, _ = run(capsys, "--root", str(world.a), "inject", "--diff", diff)
    assert rc == 0
    ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "Scar in A" in ctx and "Scar in work" not in ctx


# --- review round: --root fails closed, never traces back, never the cwd ---

BAD_ROOTS = ["", "   ", "~nosuchuser_scar_535", "A\0B"]


@pytest.mark.parametrize("raw", BAD_ROOTS, ids=["empty", "blank", "unknown-user", "nul"])
def test_unusable_root_refused_json(world, capsys, raw):
    rc, out, _ = run(capsys, "--root", raw, "check", "src/x.py", "--json")
    assert rc == 1
    assert "Scar in work" not in out
    assert refusal(out)


@pytest.mark.parametrize("raw", BAD_ROOTS, ids=["empty", "blank", "unknown-user", "nul"])
@pytest.mark.parametrize("cmd", [["brief", "--paths", "src/x.py"], ["inject", "--path", "src/x.py"]])
def test_unusable_root_refused_on_stderr(world, capsys, raw, cmd):
    rc, out, err = run(capsys, "--root", raw, *cmd)
    assert rc == 1 and out == "" and err.strip()
    assert "Traceback" not in err


def test_empty_root_is_never_the_cwd(world, capsys):
    rc, out, _ = run(capsys, "--root", "", "status", "--json")
    assert rc == 1 and "Scar in work" not in out


@pytest.mark.parametrize("target", ["+++ b/src/a\0.py"], ids=["nul-target"])
@pytest.mark.parametrize("cmd", ["check", "inject"])
def test_nul_diff_target_refused_not_traceback(world, capsys, cmd, target):
    diff = f"--- a/src/a.py\n{target}\n@@ -0,0 +1 @@\n+print(1)\n"
    argv = ["--root", str(world.a), cmd, "--diff", diff]
    if cmd == "check":
        argv.append("--json")
    rc, out, err = run(capsys, *argv)
    assert rc == 1 and "Traceback" not in err
    assert "outside --root" in (out + err) or "cannot be resolved" in (out + err)


def test_nul_path_input_refused_not_traceback(world, capsys):
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "src/a\0.py", "--json")
    assert rc == 1 and refusal(out)


def test_symlinked_store_dir_refused(world, capsys):
    c = world.tmp / "C"
    c.mkdir()
    os.symlink(world.b / ".scars", c / ".scars")
    rc, out, _ = run(capsys, "--root", str(c), "check", "src/x.py", "--json")
    assert rc == 1
    msg = refusal(out)
    assert ".scars" in msg and "outside" in msg
    assert "Scar in B" not in out


def test_scar_file_symlinked_to_another_store_refused(world, capsys):
    os.symlink(world.b / ".scars" / "0001-s1.deadend.md", world.a / ".scars" / "0002-link.deadend.md")
    rc, out, _ = run(capsys, "--root", str(world.a), "check", "src/x.py", "--json")
    assert rc == 1
    assert "0002-link.deadend.md" in refusal(out)
    assert "Scar in B" not in out


def test_candidate_symlinked_out_refused(world, capsys):
    os.symlink(world.b / ".scars" / "0001-s1.deadend.md", world.a / ".scars" / "candidates" / "x.md")
    rc, out, _ = run(capsys, "--root", str(world.a), "status", "--json")
    assert rc == 1 and "x.md" in refusal(out)


def test_scar_file_symlink_inside_store_is_allowed(world, capsys):
    os.symlink(world.a / ".scars" / "0001-s1.deadend.md", world.a / ".scars" / "0002-alias.deadend.md")
    rc, _out, _ = run(capsys, "--root", str(world.a), "check", "src/x.py", "--json")
    assert rc == 0


def test_without_root_symlinked_store_unchanged(world, capsys, monkeypatch):
    c = world.tmp / "C"
    (c / ".git").mkdir(parents=True)
    os.symlink(world.b / ".scars", c / ".scars")
    monkeypatch.chdir(c)
    rc, out, _ = run(capsys, "check", "src/x.py", "--json")
    assert rc == 0 and titles(out) == ["Scar in B"]


def test_repeated_root_refused_by_parser(world, capsys):
    with pytest.raises(SystemExit) as e:
        main(["--root", str(world.a), "--root", str(world.b), "check", "x.py"])
    assert e.value.code == 2
    assert "--root" in capsys.readouterr().err
