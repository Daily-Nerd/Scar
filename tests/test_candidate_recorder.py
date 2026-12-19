"""The candidate recorder at the five precheck entry points (#536).

A pending candidate never reaches an agent. After the real hook has spoken and
logged, the recorder measures what the candidate WOULD have matched and appends
one row to candidate-activity.jsonl. Everything an agent can observe, and every
reader of the firing log, must be unchanged by it.
"""
import io
import json
import shutil
from pathlib import Path

import pytest

from scar import hooks
from scar.cli import main
from scar.mcp import _handle
from scar.store import init_scars

ACTIVE = """\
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
  - pattern: 'lower.{0,10}sleep'
  - command: 'uv sync(?!.* --all-extras)'
evidence:
  - commit: aaa1111
status: active
---

Do not lower the sleep.
"""

CANDIDATE = """\
---
type: fence
title: Candidate on payments
severity: low
confidence: 0.5
created: 2026-12-18
authors: ["claude-code"]
anchors:
  - path: payments/
  - pattern: 'lower.{0,10}sleep'
  - command: 'uv sync(?!.* --all-extras)'
status: candidate
---

Body.
"""


def _cand_text(status="candidate", anchors="  - path: payments/\n"):
    return CANDIDATE.replace("  - path: payments/\n  - pattern: 'lower.{0,10}sleep'\n"
                             "  - command: 'uv sync(?!.* --all-extras)'\n", anchors).replace("status: candidate", f"status: {status}")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(ACTIVE)
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def add_candidate(repo, name="c.md", text=CANDIDATE):
    d = repo / ".scars" / "candidates"
    d.mkdir(exist_ok=True)
    (d / name).write_text(text)


def feed(monkeypatch, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


# ---- the five entry points -------------------------------------------------

def _claude_edit(repo, rel, command=None):
    return ["hook", "precheck"], {"tool_input": {"file_path": str(repo / rel),
                                                  "new_string": "lower the sleep"}}


def _claude_cmd(repo, rel, command="uv sync"):
    return ["hook", "precheck-command"], {"cwd": str(repo),
                                           "tool_input": {"command": command}}


def _codex_patch(repo, rel, command=None):
    patch = f"*** Begin Patch\n*** Update File: {rel}\n@@\n+lower the sleep\n*** End Patch"
    return ["hook", "codex-pretool"], {"cwd": str(repo), "tool_name": "apply_patch",
                                       "tool_use_id": "t1", "tool_input": {"command": patch}}


def _windsurf_write(repo, rel, command=None):
    return ["cascade-hook"], {"agent_action_name": "pre_write_code", "trajectory_id": "t1",
                              "tool_info": {"file_path": str(repo / rel),
                                            "edits": [{"old_string": "a", "new_string": "lower the sleep"}]}}


def _windsurf_cmd(repo, rel, command="uv sync"):
    return ["cascade-hook"], {"agent_action_name": "pre_run_command", "trajectory_id": "t1",
                              "tool_info": {"command_line": command, "cwd": str(repo)}}


# (id, builder, is_edit, anchor_kind, runtime)
ENTRIES = [
    ("claude-edit", _claude_edit, True, "edit", "claude-code"),
    ("claude-command", _claude_cmd, False, "command", "claude-code"),
    ("codex-apply-patch", _codex_patch, True, "edit", "codex"),
    ("windsurf-write", _windsurf_write, True, "edit", "windsurf"),
    ("windsurf-command", _windsurf_cmd, False, "command", "windsurf"),
]
IDS = [e[0] for e in ENTRIES]
EDITS = [e for e in ENTRIES if e[2]]


def run(entry, repo, monkeypatch, capsys, rel="payments/x.py", **kw):
    argv, payload = entry[1](repo, rel, **kw)
    feed(monkeypatch, payload)
    rc = main(argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


def rows(repo):
    from scar.firing_log import read_candidate_activity
    return read_candidate_activity(repo / "state" / "candidate-activity.jsonl")


def firing_rows(repo):
    from scar.firing_log import read_firing_log_records
    return read_firing_log_records(repo / "state" / "firing-log.jsonl")


# ---- 3.1 recording ---------------------------------------------------------

@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_a_matched_action_records_one_candidate_row(entry, repo, monkeypatch, capsys):
    add_candidate(repo)
    run(entry, repo, monkeypatch, capsys)
    (row,) = rows(repo)
    assert row["kind"] == "candidate"
    assert row["repo"] == str(repo)
    assert row["anchor_kind"] == entry[3]
    assert row["runtime"] == entry[4]
    assert not row["ts"].endswith("Z") and "+" not in row["ts"]   # naive local
    (c,) = row["candidates"]
    assert c["file"] == "candidates/c.md"
    assert len(c["anchors"]) == 12
    assert c["matched_by"] == (["path", "content_pattern"] if entry[2] else ["command"])
    for banned in ("scar_ids", "count", "violation_ids", "armed_ids", "demoted_ids"):
        assert banned not in row
    assert not any(k.startswith("verdict_") for k in row)
    assert firing_rows(repo) != [] and all("kind" not in r for r in firing_rows(repo))


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_no_match_writes_no_row(entry, repo, monkeypatch, capsys):
    add_candidate(repo, text=_cand_text(
        anchors="  - path: payments/\n  - command: 'uv sync(?!.* --all-extras)'\n"))
    run(entry, repo, monkeypatch, capsys, rel="docs/a.md", command="ls")
    assert rows(repo) == []


@pytest.mark.parametrize("entry", EDITS, ids=[e[0] for e in EDITS])
def test_editing_the_candidate_itself_is_not_its_firing(entry, repo, monkeypatch, capsys):
    add_candidate(repo, text=_cand_text(anchors="  - path: .scars/candidates/\n"))
    run(entry, repo, monkeypatch, capsys, rel=".scars/candidates/c.md")
    assert rows(repo) == []


@pytest.mark.parametrize("entry", EDITS, ids=[e[0] for e in EDITS])
def test_amendments_and_archived_are_never_evaluated(entry, repo, monkeypatch, capsys):
    add_candidate(repo, "a.md", _cand_text("amendment").replace(
        "status: amendment", "amends: 1\nstatus: amendment"))
    add_candidate(repo, "z.md", _cand_text("archived"))
    add_candidate(repo, "c.md")
    run(entry, repo, monkeypatch, capsys)
    (row,) = rows(repo)
    assert [c["file"] for c in row["candidates"]] == ["candidates/c.md"]


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_a_candidate_matches_exactly_like_an_identical_active_scar(
        entry, repo, monkeypatch, capsys):
    add_candidate(repo)
    run(entry, repo, monkeypatch, capsys)
    (row,) = rows(repo)
    fired = firing_rows(repo)[-1]["matched_by"]["1"]
    assert row["candidates"][0]["matched_by"] == fired


def test_an_unrunnable_candidate_pattern_is_skipped_and_returns_promptly(
        repo, monkeypatch, capsys):
    add_candidate(repo, text=_cand_text(anchors="  - path: payments/\n  - pattern: '(a+)+$'\n"))
    argv, payload = _claude_edit(repo, "payments/x.py")
    payload["tool_input"]["new_string"] = "a" * 60 + "!"
    feed(monkeypatch, payload)
    assert main(argv) == 0
    assert rows(repo) == []


# ---- 3.2 agent output unchanged --------------------------------------------

def _reset_state(repo):
    shutil.rmtree(repo / "state", ignore_errors=True)


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
@pytest.mark.parametrize("n_rows", [0, 500])
def test_agent_output_is_byte_identical_with_candidates(
        entry, n_rows, repo, monkeypatch, capsys):
    baseline = run(entry, repo, monkeypatch, capsys)
    assert baseline[1] or baseline[2] or baseline[0]   # the real hook spoke
    _reset_state(repo)
    add_candidate(repo)
    add_candidate(repo, "d.md", _cand_text(anchors="  - path: payments/\n  - pattern: 'x'\n"))
    if n_rows:
        (repo / "state").mkdir()
        with open(repo / "state" / "candidate-activity.jsonl", "w") as fh:
            for i in range(n_rows):
                fh.write(json.dumps({"kind": "candidate", "ts": "2026-12-18T10:00:00",
                                     "repo": str(repo), "target": f"/t/{i}"}) + "\n")
    assert run(entry, repo, monkeypatch, capsys) == baseline
    assert rows(repo) != []


def test_inject_check_and_mcp_are_byte_identical_with_candidates(
        repo, monkeypatch, capsys):
    def observe():
        outs = []
        for argv in (["inject", "--path", "payments/x.py"], ["check", "payments/x.py"]):
            rc = main(argv)
            o = capsys.readouterr()
            outs.append((rc, o.out, o.err))
        res = _handle("tools/call", {"name": "scar_query", "arguments": {
            "repo": str(repo), "path": "payments/x.py"}})
        outs.append(json.dumps(res, sort_keys=True))
        return outs
    baseline = observe()
    add_candidate(repo)
    assert observe() == baseline
    assert rows(repo) == []


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_a_failing_recorder_leaves_the_output_and_records_one_failure(
        entry, repo, monkeypatch, capsys):
    baseline = run(entry, repo, monkeypatch, capsys)
    _reset_state(repo)
    add_candidate(repo)

    def boom(record):
        raise OSError("disk on fire")
    monkeypatch.setattr(hooks, "append_candidate_activity", boom)
    assert run(entry, repo, monkeypatch, capsys) == baseline
    failures = [json.loads(x) for x in
                (repo / "state" / "hook-failures.jsonl").read_text().splitlines()]
    assert [f["hook"] for f in failures] == ["candidate-activity"]


# ---- 3.3 cooldown and reader identity --------------------------------------

def test_candidate_rows_do_not_shorten_the_cooldown(repo, monkeypatch, capsys):
    entry = ENTRIES[0]
    run(entry, repo, monkeypatch, capsys)                       # full body
    _, second, _ = run(entry, repo, monkeypatch, capsys)        # cooled: one line
    add_candidate(repo)
    with open(repo / "state" / "candidate-activity.jsonl", "a") as fh:
        for i in range(250):
            fh.write(json.dumps({"kind": "candidate", "ts": "x", "repo": str(repo)}) + "\n")
    _, third, _ = run(entry, repo, monkeypatch, capsys)
    assert third == second
    assert "Do not lower the sleep" not in third


def test_firing_log_readers_ignore_candidate_rows_in_either_file(repo, monkeypatch, capsys):
    run(ENTRIES[0], repo, monkeypatch, capsys)

    def observe():
        outs = []
        for argv in (["stats", "--json"], ["stats", "--all-repos", "--json"],
                     ["stats", "--repo", str(repo), "--json"], ["status", "--json"]):
            rc = main(argv)
            outs.append((rc, capsys.readouterr().out))
        return outs
    baseline = observe()
    other = {"kind": "candidate", "ts": "2026-12-18T10:00:00", "repo": "/elsewhere",
             "target": "/elsewhere/a.py"}
    for name in ("candidate-activity.jsonl", "firing-log.jsonl"):
        with open(repo / "state" / name, "a") as fh:
            for r in ({**other}, {**other, "repo": str(repo)}):
                fh.write(json.dumps(r) + "\n")
    assert observe() == baseline


def test_gc_leaves_firing_log_lines_alone(repo, monkeypatch, capsys):
    run(ENTRIES[0], repo, monkeypatch, capsys)
    add_candidate(repo)
    run(ENTRIES[0], repo, monkeypatch, capsys)
    before = (repo / "state" / "firing-log.jsonl").read_text()
    assert main(["gc"]) == 0
    assert (repo / "state" / "firing-log.jsonl").read_text() == before


# ---- 3.4 no state ----------------------------------------------------------

def _tree(p: Path):
    return sorted(str(x.relative_to(p)) for x in p.rglob("*"))


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_with_nowhere_to_write_the_output_is_unchanged_and_nothing_is_created(
        entry, tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".scar").write_text("a file, so ~/.scar cannot be made")  # HOME_BLOCKED
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    init_scars(repo)
    (repo / ".scars" / "0001-vendor.fence.md").write_text(ACTIVE)
    (repo / "payments").mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    baseline = run(entry, repo, monkeypatch, capsys)
    add_candidate(repo)
    snapshot = _tree(home)
    assert run(entry, repo, monkeypatch, capsys) == baseline
    assert _tree(home) == snapshot
    assert not (home / ".claude").exists()


# ---- review fix 7: the recorder really never raises, and is lazy -----------

CLAUDE_ENTRIES = [e for e in ENTRIES if e[4] == "claude-code"]


def _count_from_payload(monkeypatch, raise_on=None):
    calls = []
    real = hooks.CallSignals.from_payload.__func__

    def spy(cls, payload, *args, **kwargs):
        calls.append(1)
        if raise_on is not None and len(calls) == raise_on:
            raise RuntimeError("transcript on fire")
        return real(cls, payload, *args, **kwargs)
    monkeypatch.setattr(hooks.CallSignals, "from_payload", classmethod(spy))
    return calls


@pytest.mark.parametrize("entry", CLAUDE_ENTRIES, ids=[e[0] for e in CLAUDE_ENTRIES])
def test_a_raising_signals_builder_is_a_recorded_failure_not_an_error(
        entry, repo, monkeypatch, capsys):
    add_candidate(repo)
    baseline = run(entry, repo, monkeypatch, capsys)
    _reset_state(repo)
    calls = _count_from_payload(monkeypatch)
    run(entry, repo, monkeypatch, capsys)
    n_real = len(calls)                 # real hook calls plus the recorder's last one
    _reset_state(repo)
    # the recorder's own call is the one after the real hook's
    _count_from_payload(monkeypatch, raise_on=n_real)
    assert run(entry, repo, monkeypatch, capsys) == baseline
    failures = [json.loads(x) for x in
                (repo / "state" / "hook-failures.jsonl").read_text().splitlines()]
    assert [f["hook"] for f in failures] == ["candidate-activity"]
    assert rows(repo) == []


@pytest.mark.parametrize("entry", CLAUDE_ENTRIES, ids=[e[0] for e in CLAUDE_ENTRIES])
def test_a_zero_match_action_never_builds_signals(entry, repo, monkeypatch, capsys):
    """The recorder adds no from_payload call when nothing matched: the count
    equals what the real hook alone makes (the active scar may match)."""
    calls = _count_from_payload(monkeypatch)
    run(entry, repo, monkeypatch, capsys, rel="docs/a.md", command="ls")
    alone = len(calls)
    _reset_state(repo)
    add_candidate(repo, text=_cand_text(
        anchors="  - path: nowhere/\n  - command: 'never-matches-xyz'\n"))
    calls.clear()
    run(entry, repo, monkeypatch, capsys, rel="docs/a.md", command="ls")
    assert len(calls) == alone
    assert rows(repo) == []
