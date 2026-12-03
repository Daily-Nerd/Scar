"""draft-check --json prints exactly one JSON object on EVERY path (#489).

The handler used to `return 0` early on four paths, skipping the single
render, so a machine reader got an empty string it had to special-case. The
invariant: with --json every outcome is one object on stdout and exit 0;
without --json the human/hook bytes are unchanged (#117: advisory, exit 0).

Contract (SPEC 9.3): a path that computed no verdict carries
`triggered: null` and a `reason`; a path that computed one keeps the real
`triggered` and counts and adds `reason` only when something stopped it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scar import draftcheck, hooks, output
from scar.cli import main
from scar.store import init_scars

COUNT_KEYS = {"revert_language", "revert_commits", "reset_hard", "churn"}


def _git(tmp: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(tmp), *args], capture_output=True, check=True)


def _git_repo(tmp: Path) -> None:
    _git(tmp, "init", "-q")
    _git(tmp, "config", "user.email", "t@t.t")
    _git(tmp, "config", "user.name", "t")


def _commit(tmp: Path, name: str, message: str) -> None:
    (tmp / name).write_text("1")
    _git(tmp, "add", "-A")
    _git(tmp, "commit", "-q", "-m", message)


def _boom(*a, **k):
    raise RuntimeError("injected")


def _arrange(case: str, tmp: Path, monkeypatch) -> list[str]:
    """Build the world for one exit path; return the extra argv."""
    if case == "not_git_repo":
        return []
    if case == "git_missing":
        monkeypatch.setenv("PATH", str(tmp / "no-such-bin"))
        return []
    _git_repo(tmp)
    if case == "no_store":
        _commit(tmp, "a.py", "revert the auth change")
        return []
    init_scars(tmp)
    if case == "not_triggered":
        _commit(tmp, "a.py", "add a thing")
    elif case in ("triggered_with_store", "verdict_then_error"):
        _commit(tmp, "a.py", "revert the auth change")
        if case == "verdict_then_error":
            monkeypatch.setattr(draftcheck, "contract_text", _boom)
    elif case == "throttled":
        _commit(tmp, "a.py", "revert the auth change")
        monkeypatch.setattr(draftcheck, "is_throttled", lambda *a, **k: True)
        return ["--from-hook"]
    elif case == "internal_error":
        monkeypatch.setattr(draftcheck, "analyze", _boom)
    else:
        raise AssertionError(case)
    return []


CASES = ["not_git_repo", "git_missing", "throttled", "no_store", "not_triggered",
         "triggered_with_store", "internal_error", "verdict_then_error"]

# No verdict computed: triggered is null, only `reason` explains.
NO_VERDICT = {"not_git_repo": "not_git_repo", "git_missing": "not_git_repo",
              "throttled": "throttled", "internal_error": "error"}


@pytest.fixture
def world(tmp_path_factory, monkeypatch):
    work = tmp_path_factory.mktemp("work")
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path_factory.mktemp("state")))
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.chdir(work)
    return work


def _state() -> Path:
    return Path(os.environ["SCAR_STATE_DIR"])


@pytest.mark.parametrize("case", CASES)
def test_json_prints_exactly_one_object_and_exits_zero(case, world, monkeypatch, capsys):
    extra = _arrange(case, world, monkeypatch)
    assert main(["draft-check", "--json", *extra]) == 0
    data = json.loads(capsys.readouterr().out)  # exactly one document
    assert isinstance(data, dict)
    if case in NO_VERDICT:
        assert data == {"triggered": None, "reason": NO_VERDICT[case]}
        return
    assert COUNT_KEYS <= set(data)
    assert "message" not in data or data["triggered"] is True
    if case == "not_triggered":
        assert data["triggered"] is False and "reason" not in data
    if case == "triggered_with_store":
        assert data["triggered"] is True and isinstance(data["message"], str)
        assert "reason" not in data
    if case == "no_store":
        assert data["triggered"] is True and data["reason"] == "no_store"
        assert "message" not in data
    if case == "verdict_then_error":
        # the verdict was computed before contract_text failed: keep it
        assert data["triggered"] is True and data["reason"] == "error"
        assert data["revert_language"] == 1 and "message" not in data


# What stdout carries WITHOUT --json, pinned to the pre-fix behaviour
# (compared byte-for-byte against origin/main): silence everywhere except a
# triggered verdict with a store.
@pytest.mark.parametrize("case", CASES)
def test_without_json_the_human_bytes_are_unchanged(case, world, monkeypatch, capsys):
    extra = _arrange(case, world, monkeypatch)
    assert main(["draft-check", *extra]) == 0
    cap = capsys.readouterr()
    if case == "triggered_with_store":
        assert cap.out.strip()
    else:
        assert cap.out == ""
    if case in ("internal_error", "verdict_then_error"):
        assert "internal error (RuntimeError" in cap.err
    else:
        assert cap.err == ""


@pytest.mark.parametrize("case", ["internal_error", "verdict_then_error"])
def test_internal_error_from_hook_is_silent_and_recorded(case, world, monkeypatch, capsys):
    _arrange(case, world, monkeypatch)
    assert main(["draft-check", "--from-hook"]) == 0
    cap = capsys.readouterr()
    assert cap.out == "" and cap.err == ""
    assert [r["hook"] for r in hooks._read_hook_failures()] == ["draft-check"]


def test_git_missing_is_not_an_internal_error(world, monkeypatch, capsys):
    """repo_toplevel's contract: git unusable here is None, not a crash."""
    _arrange("git_missing", world, monkeypatch)
    assert main(["draft-check"]) == 0
    assert capsys.readouterr().err == ""
    assert hooks._read_hook_failures() == []


# --- the single render is itself guarded and recorded ------------------------

def test_a_closed_stdout_is_recorded_not_swallowed(world, monkeypatch):
    _arrange("not_triggered", world, monkeypatch)
    monkeypatch.setattr(sys, "stdout", None)
    assert main(["draft-check", "--json"]) == 0
    assert [r["hook"] for r in hooks._read_hook_failures()] == ["draft-check"]


def test_a_partial_write_never_becomes_two_objects(world, monkeypatch, capsys):
    _arrange("not_triggered", world, monkeypatch)

    def half(text="", *, end="\n"):
        sys.stdout.write("{")
        raise OSError("pipe went away")
    monkeypatch.setattr(output, "machine", half)
    assert main(["draft-check", "--json"]) == 0
    assert capsys.readouterr().out == "{"          # one render, no second object
    assert [r["hook"] for r in hooks._read_hook_failures()] == ["draft-check"]


def test_a_failure_after_the_render_does_not_print_a_second_object(world, monkeypatch, capsys):
    _arrange("triggered_with_store", world, monkeypatch)
    monkeypatch.setattr(draftcheck, "touch_throttle", _boom)
    assert main(["draft-check", "--json", "--from-hook"]) == 0
    data = json.loads(capsys.readouterr().out)  # one document, the verdict
    assert data["triggered"] is True and "reason" not in data
    assert [r["hook"] for r in hooks._read_hook_failures()] == ["draft-check"]


def test_a_closed_stderr_cannot_land_on_stdout(world, monkeypatch, capsys):
    _arrange("internal_error", world, monkeypatch)
    monkeypatch.setattr(sys, "stderr", None)
    assert main(["draft-check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"triggered": None, "reason": "error"}
    assert [r["hook"] for r in hooks._read_hook_failures()] == ["draft-check"]


# --- the throttle marker is touched by a real nudge and nothing else --------

def _markers() -> list[Path]:
    return sorted(_state().glob("*-throttle"))


@pytest.mark.parametrize("case", ["not_git_repo", "not_triggered", "no_store",
                                  "internal_error", "verdict_then_error"])
def test_only_a_real_nudge_touches_the_throttle(case, world, monkeypatch):
    extra = _arrange(case, world, monkeypatch)
    assert main(["draft-check", "--from-hook", *extra]) == 0
    assert _markers() == []


def test_a_real_nudge_touches_the_throttle(world, monkeypatch, capsys):
    _arrange("triggered_with_store", world, monkeypatch)
    assert main(["draft-check", "--from-hook"]) == 0
    assert len(_markers()) == 1


def test_a_throttled_run_does_not_refresh_the_marker(world, monkeypatch):
    _arrange("triggered_with_store", world, monkeypatch)
    draftcheck.touch_throttle(_state(), Path.cwd())
    (marker,) = _markers()
    old = marker.stat().st_mtime - 1800
    os.utime(marker, (old, old))
    assert main(["draft-check", "--from-hook"]) == 0
    assert marker.stat().st_mtime == old
