"""Golden output of every show/demote decision, captured BEFORE the refactor
that moves the decision into one owner (#545, slice 1a of injection-holdout).

Each scenario drives a real entry point (`scar hook precheck`, `precheck-command`,
`codex-pretool`, `cascade-hook`, `scar inject`, `scar stats --json`) and pins the
byte-for-byte stdout, stderr, exit code, firing-log rows and, for Windsurf, the
fire-state keys. The expected data lives in tests/fixtures/golden/disposition.json.

Only two things are normalized: the naive-local `ts` of a row (and the
fire-state timestamps), and the temp repo path, which becomes `<REPO>`.

The refactor must leave this file green without touching the JSON. A change
that is MEANT to move an output regenerates the JSON in the same commit and the
diff is the review:

    GOLDEN_REGEN=1 uv run pytest tests/test_disposition_golden.py

(The env var is not `SCAR_*` on purpose: the suite's conftest strips that prefix.)
"""

import io
import json
import os
from pathlib import Path

import pytest

from scar import cascade, firing_log
from scar.cli import main
from scar.store import init_scars

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden" / "disposition.json"
REGEN = os.environ.get("GOLDEN_REGEN") == "1"
_REGEN_BUFFER: dict = {}

FENCE = r"""---
id: 1
type: fence
title: Sleep is 7s for vendor window
severity: critical
confidence: 0.9
created: 2026-08-28
authors: [mara]
anchors:
  - path: payments/
  - pattern: 'lower.{0,20}sleep'
evidence:
  - issue: 545
violation: 'sleep\([0-6]\)'
status: active
---

Do not lower the sleep.
"""

PATH_ONLY = """---
id: 3
type: fence
title: Payments is a frozen area
severity: high
confidence: 0.8
created: 2026-08-28
authors: [mara]
anchors:
  - path: payments/
evidence:
  - issue: 545
status: active
---

Ask before touching payments.
"""

COMMAND_SCAR = r"""---
id: 2
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-08-28
authors: [mara]
anchors:
  - command: 'uv sync(?!.* --all-extras)'
evidence:
  - issue: 545
status: active
---

Always run uv sync --all-extras.
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-sleep.fence.md").write_text(FENCE)
    (tmp_path / ".scars" / "0003-frozen.fence.md").write_text(PATH_ONLY)
    (tmp_path / ".scars" / "0002-uv.deadend.md").write_text(COMMAND_SCAR)
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def crowd(repo, *, content=True):
    """Make exactly five matches so the fatigue cap (top_k 3) cuts two. Content
    scars for edits, command scars for commands."""
    if content:
        (repo / ".scars" / "0003-frozen.fence.md").unlink()
        for i in range(4, 8):
            (repo / ".scars" / f"{i:04d}-crowd.fence.md").write_text(
                FENCE.replace("id: 1", f"id: {i}").replace(
                    "Sleep is 7s for vendor window", f"Crowd scar {i}"))
    else:
        for i in range(4, 8):
            (repo / ".scars" / f"{i:04d}-crowd.deadend.md").write_text(
                COMMAND_SCAR.replace("id: 2", f"id: {i}").replace(
                    "Bare uv sync strips extras", f"Crowd command {i}"))


# --- harness -----------------------------------------------------------------

def _norm(text: str, repo: Path) -> str:
    for p in {str(repo), str(repo.resolve())}:
        text = text.replace(p, "<REPO>")
    return text


def _rows(repo: Path) -> list[dict]:
    path = repo / "state" / "firing-log.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        rec.pop("ts", None)
        out.append(json.loads(_norm(json.dumps(rec), repo)))
    return out


def _fire_state_keys(repo: Path) -> list[str]:
    path = cascade.fire_state_path()
    if not path.exists():
        return []
    return sorted(_norm(k, repo) for k in json.loads(path.read_text(encoding="utf-8")))


class Run:
    """One scenario: any number of invocations of real entry points."""

    def __init__(self, repo, monkeypatch, capsys, fire_state=False):
        self.repo, self.mp, self.capsys = repo, monkeypatch, capsys
        self.steps: list[dict] = []
        self.fire_state = fire_state

    def call(self, argv, payload=None):
        self.capsys.readouterr()
        if payload is not None:
            self.mp.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        rc = main(argv)
        cap = self.capsys.readouterr()
        self.steps.append({"argv": argv, "rc": rc,
                           "stdout": _norm(cap.out, self.repo),
                           "stderr": _norm(cap.err, self.repo)})
        return rc

    def observed(self) -> dict:
        obs = {"steps": self.steps, "rows": _rows(self.repo)}
        if self.fire_state:
            obs["fire_state_keys"] = _fire_state_keys(self.repo)
        return obs


def check(name: str, obs: dict) -> None:
    # Round-trip through JSON so tuples and the like compare as stored.
    obs = json.loads(json.dumps(obs))
    if REGEN:
        _REGEN_BUFFER[name] = obs
        data = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
        data[name] = obs
        GOLDEN.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                          encoding="utf-8")
        return
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))[name]
    assert obs == expected


# --- payload builders --------------------------------------------------------

def claude_edit(repo, new_string, rel="payments/retry.py", n=1):
    return {"tool_use_id": f"toolu-{n}", "tool_input": {
        "file_path": str(repo / rel), "new_string": new_string}}


def claude_cmd(repo, command, n=1):
    return {"tool_use_id": f"toolu-{n}", "cwd": str(repo),
            "tool_input": {"command": command}}


def codex_patch(repo, patch, n=1):
    return {"session_id": "s", "turn_id": "t", "cwd": str(repo),
            "hook_event_name": "PreToolUse", "tool_name": "apply_patch",
            "tool_use_id": f"exec-{n}", "tool_input": {"command": patch}}


def codex_bash(repo, command, n=1):
    return {"cwd": str(repo), "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_use_id": f"exec-{n}", "tool_input": {"command": command}}


def patch_for(*pairs):
    body = "*** Begin Patch\n"
    for rel, line in pairs:
        body += f"*** Update File: {rel}\n@@\n+{line}\n"
    return body + "*** End Patch"


def ws_write(repo, new_string, trajectory="t1", rel="payments/retry.py"):
    return {"agent_action_name": "pre_write_code", "trajectory_id": trajectory,
            "tool_info": {"file_path": str(repo / rel),
                          "edits": [{"old_string": "x = 1", "new_string": new_string}]}}


def ws_cmd(repo, command, trajectory="t1"):
    return {"agent_action_name": "pre_run_command", "trajectory_id": trajectory,
            "tool_info": {"command_line": command, "cwd": str(repo)}}


# --- Claude Code: edit precheck ---------------------------------------------

def test_claude_edit_full_body_and_path_only_demotion(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck"], claude_edit(repo, "lower the sleep to 3"))
    check("claude_edit_full_and_path_only", r.observed())


def test_claude_edit_path_only_alone(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck"], claude_edit(repo, "x = 1"))
    check("claude_edit_path_only_only", r.observed())


def test_claude_edit_cooldown_demotion(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck"], claude_edit(repo, "lower the sleep to 3", n=1))
    r.call(["hook", "precheck"], claude_edit(repo, "lower the sleep to 3", n=2))
    check("claude_edit_cooldown", r.observed())


def test_claude_edit_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo)
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck"], claude_edit(repo, "lower the sleep to 3"))
    check("claude_edit_fatigue", r.observed())


def test_claude_edit_no_block_host_never_blocks(repo, monkeypatch, capsys):
    """Claude Code precheck is advisory: even a critical content match exits 0."""
    r = Run(repo, monkeypatch, capsys)
    rc = r.call(["hook", "precheck"], claude_edit(repo, "lower the sleep to 3"))
    assert rc == 0
    check("claude_edit_exit_zero", r.observed())


# --- Claude Code: command precheck ------------------------------------------

def test_claude_command_full_body(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck-command"], claude_cmd(repo, "uv sync"))
    check("claude_command_full", r.observed())


def test_claude_command_cooldown_demotion(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck-command"], claude_cmd(repo, "uv sync", n=1))
    r.call(["hook", "precheck-command"], claude_cmd(repo, "uv sync", n=2))
    check("claude_command_cooldown", r.observed())


def test_claude_command_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo, content=False)
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck-command"], claude_cmd(repo, "uv sync"))
    check("claude_command_fatigue", r.observed())


# --- Codex: apply_patch -------------------------------------------------------

def test_codex_patch_one_target(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"],
           codex_patch(repo, patch_for(("payments/a.py", "lower the sleep to 3"))))
    check("codex_patch_one_target", r.observed())


def test_codex_patch_two_targets(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch_for(
        ("payments/a.py", "lower the sleep to 3"), ("payments/b.py", "x = 1"))))
    check("codex_patch_two_targets", r.observed())


def test_codex_patch_cooldown_demotion(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    patch = patch_for(("payments/a.py", "lower the sleep to 3"))
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch, n=1))
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch, n=2))
    check("codex_patch_cooldown", r.observed())


def _area_scar(repo, scar_id, anchor, pattern=None):
    text = FENCE.replace("id: 1", f"id: {scar_id}").replace("payments/", anchor).replace(
        "Sleep is 7s for vendor window", f"Area scar {scar_id}")
    text = text.replace("  - pattern: 'lower.{0,20}sleep'\n",
                        f"  - pattern: '{pattern}'\n" if pattern else "")
    (repo / ".scars" / f"{scar_id:04d}-area.fence.md").write_text(text)


def test_codex_patch_mixed_targets_two_files_shown_in_the_last_4h(repo, monkeypatch, capsys):
    """Codex looks up "already shown" once per TARGET, and a patch ranks one
    match per scar, so the input that matters is a patch whose files differ.
    Step 1 shows scars 1 and 3 on payments/a.py and scar 5 on billing/b.py. In
    step 2 all three come back in one patch: scar 1 on cooldown, scar 3 path-only
    AND recently shown, scar 5 on cooldown, each judged against ITS OWN target.
    Captured from main, never from the branch."""
    _area_scar(repo, 5, "billing/", "billing_op")
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch_for(
        ("payments/a.py", "lower the sleep to 3"),
        ("billing/b.py", "billing_op one")), n=1))
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch_for(
        ("payments/a.py", "lower the sleep to 4"),
        ("billing/b.py", "billing_op two")), n=2))
    check("codex_patch_mixed_targets_shown", r.observed())


def test_codex_patch_mixed_targets_shown_fresh_and_path_only(repo, monkeypatch, capsys):
    """Step 1 shows scar 1 on payments/a.py only. Step 2 is one patch over a.py
    (scar 1, cooldown), docs/d.py (scar 7, fresh content, full body) and
    ledger/c.py (scar 6, fresh, path-only). Captured from main."""
    (repo / ".scars" / "0003-frozen.fence.md").unlink()
    _area_scar(repo, 6, "ledger/")
    _area_scar(repo, 7, "docs/", "docs_op")
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_patch(
        repo, patch_for(("payments/a.py", "lower the sleep to 3")), n=1))
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch_for(
        ("payments/a.py", "lower the sleep to 4"),
        ("docs/d.py", "docs_op one"),
        ("ledger/c.py", "x = 1")), n=2))
    check("codex_patch_mixed_targets_fresh", r.observed())


def test_codex_patch_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo)
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_patch(repo, patch_for(
        ("payments/a.py", "lower the sleep to 3"),
        ("payments/b.py", "lower the sleep to 4"))))
    check("codex_patch_fatigue", r.observed())


# --- Codex: Bash --------------------------------------------------------------

def test_codex_bash_full_body(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_bash(repo, "uv sync"))
    check("codex_bash_full", r.observed())


def test_codex_bash_cooldown_demotion(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_bash(repo, "uv sync", n=1))
    r.call(["hook", "codex-pretool"], codex_bash(repo, "uv sync", n=2))
    check("codex_bash_cooldown", r.observed())


def test_codex_bash_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo, content=False)
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "codex-pretool"], codex_bash(repo, "uv sync"))
    check("codex_bash_fatigue", r.observed())


# --- Windsurf: pre_write_code -------------------------------------------------

def test_windsurf_write_block_and_surface_only(repo, monkeypatch, capsys):
    """Content match blocks (exit 20, stderr, fire-state, row); the path-only
    match goes to the human on stdout and is never logged."""
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    rc = r.call(["cascade-hook"], ws_write(repo, "lower the sleep to 3"))
    assert rc == cascade.BLOCK_EXIT
    check("windsurf_write_block", r.observed())


def test_windsurf_write_retry_proceeds(repo, monkeypatch, capsys):
    """The block is once per (trajectory, scar, target): the retry is shown to
    the human only, exits 0 and writes no second row."""
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    r.call(["cascade-hook"], ws_write(repo, "lower the sleep to 3"))
    rc = r.call(["cascade-hook"], ws_write(repo, "lower the sleep to 3"))
    assert rc == 0
    check("windsurf_write_retry", r.observed())


def test_windsurf_write_path_only_never_blocks(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    rc = r.call(["cascade-hook"], ws_write(repo, "x = 1"))
    assert rc == 0
    check("windsurf_write_path_only", r.observed())


def test_windsurf_write_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo)
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    r.call(["cascade-hook"], ws_write(repo, "lower the sleep to 3"))
    check("windsurf_write_fatigue", r.observed())


def test_windsurf_write_remember_failure_shows_instead_of_blocking(repo, monkeypatch, capsys):
    """If the fire state cannot be written the action must not be blocked (the
    retry could never be let through): everything goes to the human, no row."""
    monkeypatch.setattr(cascade, "_remember_fired", lambda keys: False)
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    rc = r.call(["cascade-hook"], ws_write(repo, "lower the sleep to 3"))
    assert rc == 0
    check("windsurf_write_remember_failure", r.observed())


# --- Windsurf: pre_run_command ------------------------------------------------

def test_windsurf_command_block(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    rc = r.call(["cascade-hook"], ws_cmd(repo, "uv sync"))
    assert rc == cascade.BLOCK_EXIT
    check("windsurf_command_block", r.observed())


def test_windsurf_command_retry_proceeds(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    r.call(["cascade-hook"], ws_cmd(repo, "uv sync"))
    rc = r.call(["cascade-hook"], ws_cmd(repo, "uv sync"))
    assert rc == 0
    check("windsurf_command_retry", r.observed())


def test_windsurf_command_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo, content=False)
    r = Run(repo, monkeypatch, capsys, fire_state=True)
    r.call(["cascade-hook"], ws_cmd(repo, "uv sync"))
    check("windsurf_command_fatigue", r.observed())


# --- scar inject (pull channel) ----------------------------------------------

def test_inject_full_body_and_path_only_demotion(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["inject", "--path", "payments/retry.py", "--content", "lower the sleep to 3"])
    check("inject_full_and_path_only", r.observed())


def test_inject_path_only_alone(repo, monkeypatch, capsys):
    r = Run(repo, monkeypatch, capsys)
    r.call(["inject", "--path", "payments/retry.py", "--content", "x = 1"])
    check("inject_path_only_only", r.observed())


def test_inject_has_no_cooldown_and_writes_no_row(repo, monkeypatch, capsys):
    """A recently fired scar still renders in full on the pull channel, and the
    pull writes nothing to the log: the only rows are the two hook firings."""
    r = Run(repo, monkeypatch, capsys)
    r.call(["hook", "precheck"], claude_edit(repo, "lower the sleep to 3"))
    r.call(["inject", "--path", "payments/retry.py", "--content", "lower the sleep to 3"])
    obs = r.observed()
    assert len(obs["rows"]) == 1
    check("inject_after_hook_firing", obs)


def test_inject_fatigue_header(repo, monkeypatch, capsys):
    crowd(repo)
    r = Run(repo, monkeypatch, capsys)
    r.call(["inject", "--path", "payments/retry.py", "--content", "lower the sleep to 3"])
    check("inject_fatigue", r.observed())


# --- scar stats --json on a fixed log ----------------------------------------

def _freeze_age(monkeypatch):
    """`age_in_days` reads the wall clock, the one time-dependent value in the
    stats output. Fix it through its owner so the golden is stable."""
    from scar import clock
    monkeypatch.setattr(clock, "age_in_days",
                        lambda ts: 110 if isinstance(ts, str) else None)


def _stats_rows(repo):
    R = str(repo)
    return [
        {"ts": "2026-08-30T09:00:00", "repo": R, "target": "a.py", "scar_ids": [1, 3],
         "count": 2, "armed_ids": [1], "verdict_expected": True, "edit_id": "e1",
         "demoted_ids": [3], "demotion_reasons": {"3": "path-only"},
         "matched": {"total": 2, "content": 1, "path_only": 1}, "anchor_kind": "edit",
         "runtime": "claude-code", "block_capable": False},
        {"ts": "2026-08-30T09:01:00", "repo": R, "target": "a.py", "scar_ids": [1, 3],
         "count": 2, "armed_ids": [1], "verdict_expected": True, "edit_id": "e2",
         "demoted_ids": [1, 3], "demotion_reasons": {"1": "cooldown", "3": "path-only"},
         "matched": {"total": 2, "content": 1, "path_only": 1}, "anchor_kind": "edit",
         "runtime": "claude-code", "block_capable": False},
        {"ts": "2026-08-30T09:02:00", "repo": R, "target": "uv sync", "scar_ids": [2],
         "count": 1, "armed_ids": [], "demoted_ids": [2],
         "demotion_reasons": {"2": "cooldown"},
         "matched": {"total": 1, "content": 1, "path_only": 0}, "anchor_kind": "command",
         "runtime": "claude-code"},
        {"ts": "2026-08-30T09:00:30", "repo": R, "target": "a.py", "violation_ids": [1],
         "count": 1, "verdict_observed": True, "edit_id": "e1"},
        {"ts": "2026-08-30T09:01:30", "repo": R, "target": "a.py", "violation_ids": [],
         "count": 0, "verdict_observed": True, "edit_id": "e2", "verdict_armed_ids": [1]},
    ]


@pytest.fixture
def stats_run(repo, monkeypatch, capsys):
    _freeze_age(monkeypatch)
    state = repo / "state"
    state.mkdir(parents=True, exist_ok=True)
    with (state / "firing-log.jsonl").open("w", encoding="utf-8") as fh:
        for rec in _stats_rows(repo):
            fh.write(json.dumps(rec) + "\n")
    return Run(repo, monkeypatch, capsys)


def test_stats_json_on_a_fixture_log(stats_run):
    stats_run.call(["stats", "--json"])
    obs = stats_run.observed()
    obs.pop("rows")  # the fixture log is an input here, not an output
    # Key ORDER of `stats --json` follows set iteration and changes with the
    # interpreter's hash seed, so the contract pinned is the parsed object.
    step = obs["steps"][0]
    step["stdout"] = json.loads(step["stdout"])
    check("stats_json", obs)


def test_near_miss_preserves_stats_json_golden(stats_run):
    assert firing_log.append_near_miss({
        "ts": "2026-08-30T09:02:00", "repo": str(stats_run.repo), "scar_id": 1,
        "session_key": "a" * 64, "grade": "area_check", "seconds_since_firing": 60,
        "command_class": "search", "path_overlap_count": 1,
    })
    assert firing_log.read_near_misses(firing_log.near_miss_path())
    assert stats_run.call(["stats", "--json"]) == 0
    actual = json.loads(stats_run.steps[0]["stdout"])
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["stats_json"]["steps"][0]["stdout"]
    # The 1a golden sorts keys. Compare the same bytes regardless of hash seed.
    for key in ("compliance", "injection_rate"):
        assert json.dumps(actual[key], sort_keys=True).encode() == (
            json.dumps(golden[key], sort_keys=True).encode())


def test_stats_human_reason_counts_on_a_fixture_log(stats_run):
    """The ~3133 reason-count output: the human report that counts path-only
    and cooldown demotions out of the same constants the hooks write."""
    stats_run.call(["stats"])
    obs = stats_run.observed()
    obs.pop("rows")
    check("stats_human", obs)
