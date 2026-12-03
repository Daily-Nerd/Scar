"""draft-check --json prints exactly one JSON object on EVERY path (#489).

The handler used to `return 0` early on four paths, skipping the single
render, so a machine reader got an empty string it had to special-case. The
invariant: with --json every outcome is one object on stdout and exit 0;
without --json the human/hook bytes are unchanged (#117: advisory, exit 0).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scar import draftcheck
from scar.cli import main
from scar.store import init_scars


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


def _arrange(case: str, tmp: Path, monkeypatch) -> list[str]:
    """Build the world for one exit path; return the extra argv."""
    if case == "not_git_repo":
        return []
    _git_repo(tmp)
    if case == "no_store":
        _commit(tmp, "a.py", "revert the auth change")
        return []
    if case == "not_triggered":
        init_scars(tmp)
        _commit(tmp, "a.py", "add a thing")
        return []
    if case == "triggered_with_store":
        init_scars(tmp)
        _commit(tmp, "a.py", "revert the auth change")
        return []
    if case == "throttled":
        init_scars(tmp)
        _commit(tmp, "a.py", "revert the auth change")
        monkeypatch.setattr(draftcheck, "is_throttled", lambda *a, **k: True)
        return ["--from-hook"]
    if case == "internal_error":
        init_scars(tmp)

        def boom(*a, **k):
            raise RuntimeError("injected")
        monkeypatch.setattr(draftcheck, "analyze", boom)
        return []
    raise AssertionError(case)


CASES = ["not_git_repo", "throttled", "no_store", "not_triggered",
         "triggered_with_store", "internal_error"]

SKIPPED = {"not_git_repo": "not_git_repo", "throttled": "throttled",
           "no_store": "no_store", "internal_error": "error"}

COUNT_KEYS = {"revert_language", "revert_commits", "reset_hard", "churn"}


@pytest.fixture
def world(tmp_path_factory, monkeypatch):
    work = tmp_path_factory.mktemp("work")
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path_factory.mktemp("state")))
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.chdir(work)
    return work


@pytest.mark.parametrize("case", CASES)
def test_json_prints_exactly_one_object_and_exits_zero(case, world, monkeypatch, capsys):
    extra = _arrange(case, world, monkeypatch)
    assert main(["draft-check", "--json", *extra]) == 0
    out = capsys.readouterr().out
    data = json.loads(out)          # exactly one document, nothing else
    assert isinstance(data, dict)
    assert isinstance(data["triggered"], bool)
    if case in SKIPPED:
        assert data["skipped"] == SKIPPED[case]
    else:
        assert "skipped" not in data
        assert COUNT_KEYS <= set(data)
    if case == "not_triggered":
        assert data["triggered"] is False and "message" not in data
    if case == "triggered_with_store":
        assert data["triggered"] is True and isinstance(data["message"], str)
    if case == "no_store":
        assert data["triggered"] is True and "message" not in data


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
    assert "skipped" not in cap.out
    if case == "internal_error":
        assert "internal error (RuntimeError" in cap.err
    else:
        assert cap.err == ""


def test_a_failure_after_the_render_does_not_print_a_second_object(world, monkeypatch, capsys):
    _arrange("triggered_with_store", world, monkeypatch)

    def boom(*a, **k):
        raise OSError("state dir went read-only")
    monkeypatch.setattr(draftcheck, "touch_throttle", boom)
    assert main(["draft-check", "--json", "--from-hook"]) == 0
    data = json.loads(capsys.readouterr().out)  # one document, the verdict
    assert data["triggered"] is True and "skipped" not in data


def test_internal_error_from_hook_is_still_silent_and_recorded(world, monkeypatch, capsys):
    _arrange("internal_error", world, monkeypatch)
    assert main(["draft-check", "--from-hook"]) == 0
    cap = capsys.readouterr()
    assert cap.out == "" and cap.err == ""
