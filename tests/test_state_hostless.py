"""A machine with no ~/.claude must never grow one because of Scar (#538).

Every fallback of the state link (the link or real folder cannot be made) used
to hand writers the legacy path ``~/.claude/scar-state``, whose ``mkdir(parents)``
created ``~/.claude`` and made host detection report Claude Code. Without
``~/.claude`` Scar now writes no state at all in a fallback: the owner hands out
a path no writer can create, hooks stay silent, and doctor names the cause.
With ``~/.claude`` present a fallback keeps using the legacy folder.

The matrix runs the real CLI in a child process with HOME = a temp dir.
"""

import json
import os
import subprocess
import sys

import pytest

from scar import state
from scar.store import init_scars

FENCE = """\
---
id: 1
type: fence
title: Sleep is 7s for vendor window
severity: critical
confidence: 0.9
created: 2026-06-09
authors: [mara]
anchors:
  - path: payments/
evidence:
  - commit: aaa1111
status: active
---

Do not lower the sleep.
"""


def _scar_home_is_a_file(h, elsewhere):
    (h / ".scar").write_text("not a folder")


def _state_is_an_unmarked_folder(h, elsewhere):
    (h / ".scar" / "state").mkdir(parents=True)


def _state_is_a_file(h, elsewhere):
    (h / ".scar").mkdir()
    (h / ".scar" / "state").write_text("file")


def _state_links_elsewhere(h, elsewhere):
    (h / ".scar").mkdir()
    (h / ".scar" / "state").symlink_to(elsewhere)


FALLBACKS = {
    "home-blocked": (_scar_home_is_a_file, "home-blocked"),
    "occupied-folder": (_state_is_an_unmarked_folder, "occupied"),
    "occupied-file": (_state_is_a_file, "occupied"),
    "foreign-link": (_state_links_elsewhere, "foreign-link"),
}


@pytest.fixture(params=sorted(FALLBACKS))
def scenario(request, tmp_path):
    return request.param, tmp_path


def _build(tmp_path, name, host):
    h = tmp_path / "home"
    h.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    if host:
        (h / ".claude").mkdir()
    FALLBACKS[name][0](h, elsewhere)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-c", "user.email=a@b.c", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    init_scars(repo)
    (repo / ".scars" / "0001-vendor.fence.md").write_text(FENCE)
    (repo / "payments").mkdir()
    (repo / "payments" / "retry.py").write_text("x = 1\n")
    subprocess.run(git + ["add", "-A"], cwd=repo, check=True)
    subprocess.run(git + ["commit", "-qm", "init"], cwd=repo, check=True,
                   env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})
    return h, repo, elsewhere


def _run(h, repo, tmp_path, argv, stdin=""):
    nobin = tmp_path / "nobin"
    nobin.mkdir(exist_ok=True)
    env = {"HOME": str(h), "PATH": str(nobin), "LANG": "C.UTF-8",
           "CODEX_HOME": str(h / ".codex")}
    return subprocess.run(
        [sys.executable, "-c",
         "import sys; from scar.cli import main; sys.exit(main(sys.argv[1:]))", *argv],
        env=env, cwd=repo, input=stdin, capture_output=True, text=True, timeout=120)


def _transcript(tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text("\n".join(json.dumps(x) for x in [
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "That failed, reverting to the original."}]}},
        {"type": "user", "message": {"content": [
            {"type": "text", "text": "yeah that broke, go back"}]}}]))
    return t


def _hooks(repo, tmp_path):
    """(name, argv, stdin) for every hook entry that writes state."""
    edit = {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                           "new_string": "time.sleep(3)"}, "cwd": str(repo),
            "session_id": "s1", "tool_name": "Edit"}
    stop = {"session_id": "s1", "transcript_path": str(_transcript(tmp_path)),
            "cwd": str(repo)}
    cascade = {"agent_action_name": "pre_write_code", "trajectory_id": "t1",
               "tool_info": {"file_path": str(repo / "payments" / "retry.py"),
                             "edits": [{"old_string": "x = 1",
                                        "new_string": "lower the sleep to 3"}]}}
    return [
        ("precheck", ["hook", "precheck"], json.dumps(edit)),
        ("stop-drafter", ["hook", "stop-drafter"], json.dumps(stop)),
        ("draft-check", ["draft-check", "--from-hook"], ""),
        ("cascade-hook", ["cascade-hook"], json.dumps(cascade)),
    ]


@pytest.mark.parametrize("host", [False, True], ids=["hostless", "claude-present"])
def test_every_entry_point_on_every_fallback(scenario, host):
    name, tmp_path = scenario
    h, repo, _ = _build(tmp_path, name, host)
    runs = [("human status", ["status"], ""),
            ("human check", ["check", "payments/retry.py"], ""),
            ("json check", ["check", "--json", "payments/retry.py"], ""),
            ("json draft-check", ["draft-check", "--json"], ""),
            *_hooks(repo, tmp_path)]
    for label, argv, stdin in runs:
        proc = _run(h, repo, tmp_path, argv, stdin)
        assert proc.returncode in (0, 2) or label.startswith("human"), (label, proc.stderr)
        if not host:
            assert not (h / ".claude").exists(), f"{label} created ~/.claude: {proc.stderr}"
        if label in {n for n, _, _ in _hooks(repo, tmp_path)}:
            assert proc.returncode == 0, (label, proc.stderr)
            assert proc.stderr == "", (label, proc.stderr)
            assert "SCAR_STATE_DIR" not in proc.stdout, (label, proc.stdout)
            if not host and label in ("stop-drafter", "draft-check"):
                assert proc.stdout == "", (label, proc.stdout)
            if not host and label == "cascade-hook":
                # state cannot be recorded, so the scar is shown once as the
                # one-line UI note it always was, never a block that can't lift
                assert proc.stdout.startswith("scar [#1]"), proc.stdout
        if label.startswith("json"):
            assert proc.stderr == "", (label, proc.stderr)
            json.loads(proc.stdout)  # still exactly one JSON document
    assert (h / ".claude").exists() is host


@pytest.mark.parametrize("host", [False, True], ids=["hostless", "claude-present"])
def test_doctor_names_the_cause_and_the_fix(scenario, host):
    name, tmp_path = scenario
    h, repo, elsewhere = _build(tmp_path, name, host)
    proc = _run(h, repo, tmp_path, ["agent", "doctor"])
    out = proc.stdout
    assert f"fallback: {FALLBACKS[name][1]}" in out, out
    assert "SCAR_STATE_DIR" in out
    assert str(h / ".scar") in out
    if not host:
        assert "no state is written" in out
        assert not (h / ".claude").exists()


def test_a_human_command_repeats_its_notice_when_nothing_can_be_recorded(scenario):
    name, tmp_path = scenario
    h, repo, _ = _build(tmp_path, name, False)
    for _ in range(2):
        proc = _run(h, repo, tmp_path, ["status"])
        assert "SCAR_STATE_DIR" in proc.stderr, proc.stderr
    assert not (h / ".claude").exists()


# --- the owner: in-process, no subprocess ------------------------------------


@pytest.fixture
def bare(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    return h


def test_the_no_state_path_cannot_be_created_by_any_writer(bare):
    (bare / ".scar").write_text("x")
    d = state.state_dir()
    assert d == state.NO_STATE
    with pytest.raises(OSError):
        d.mkdir(parents=True, exist_ok=True)
    with pytest.raises(OSError):
        (d / "firing-log.jsonl").write_text("row\n")
    assert list(bare.iterdir()) == [bare / ".scar"]


def test_no_symlink_on_a_hostless_machine_writes_no_state_and_creates_nothing(bare, monkeypatch):
    def refuse(*a, **k):
        raise OSError("no symlinks")

    monkeypatch.setattr(os, "symlink", refuse)
    # Host-less goes down the real-folder path, which needs no symlink.
    assert state.resolve().status is state.Status.OWN_HOME
    assert not (bare / ".claude").exists()


def test_with_a_host_a_fallback_keeps_the_legacy_folder(bare):
    (bare / ".claude").mkdir()
    (bare / ".scar").write_text("x")
    assert state.state_dir() == bare / ".claude" / "scar-state"


def test_notice_never_creates_a_folder_and_has_no_marker_when_hostless(bare):
    (bare / ".scar").write_text("x")
    first = state.notice()
    assert first and state.notice() == first
    assert list(bare.iterdir()) == [bare / ".scar"]


def test_describe_says_no_state_is_written_and_names_the_path(bare):
    (bare / ".scar").write_text("x")
    text = "\n".join(state.describe())
    assert "no state is written" in text and str(bare / ".scar") in text
    assert "SCAR_STATE_DIR" in text


# --- minors ------------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs permission bits")
def test_a_permission_error_making_the_link_is_home_blocked_not_no_symlink(bare):
    (bare / ".claude").mkdir()
    (bare / ".scar").mkdir()
    (bare / ".scar").chmod(0o500)
    try:
        res = state.resolve()
    finally:
        (bare / ".scar").chmod(0o700)
    assert res.status is state.Status.HOME_BLOCKED
    assert "Developer Mode" not in "\n".join(state.describe(res))


def test_a_failed_link_leaves_no_empty_scar_folder(bare, monkeypatch):
    (bare / ".claude").mkdir()

    def refuse(*a, **k):
        raise OSError("no symlinks")

    monkeypatch.setattr(os, "symlink", refuse)
    assert state.resolve().status is state.Status.NO_SYMLINK
    assert not (bare / ".scar").exists()


def test_a_scar_folder_that_already_existed_is_not_removed(bare, monkeypatch):
    (bare / ".claude").mkdir()
    (bare / ".scar").mkdir()

    def refuse(*a, **k):
        raise OSError("no symlinks")

    monkeypatch.setattr(os, "symlink", refuse)
    state.resolve()
    assert (bare / ".scar").is_dir()
