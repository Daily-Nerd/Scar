"""A hashed `session_key` on every firing row (#547).

The key says which conversation a call belongs to, so a later reader can join
firings and verdicts per session without the log ever holding the host's raw
id. Hosts: Claude Code and Codex send `session_id`, Windsurf sends
`trajectory_id`.

Guarantees pinned here:

1. Present: a 64-hex key equal to the documented hash of (runtime, raw id).
2. Absent: when the host gave no non-empty string id the key is omitted and
   `session_key` is listed in `absent_keys` (#310). Never null, never the hash
   of an empty string, never the hash of the literal "unknown".
3. The raw id never reaches the log.
"""

from __future__ import annotations

import hashlib
import io
import json
import re

import pytest

from scar.cli import main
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
  - pattern: "lower.{0,10}sleep"
evidence:
  - commit: aaa1111
violation: "sleep\\(3\\)"
status: active
---

Do not lower the sleep.
"""

COMMAND_SCAR = """\
---
id: 2
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-07-30
authors: ["kib"]
anchors:
  - command: "uv sync(?!.* --all-extras)"
evidence:
  - issue: 175
status: active
---

Always run uv sync --all-extras.
"""

RAW = "SENTINEL-raw-session-id-7f3a"
COMMAND_SENTINEL = "SENTINEL-command-text-5c1e"
PATCH = """*** Begin Patch
*** Update File: payments/a.py
@@
+lower the sleep to 3
*** End Patch"""


def expected_key(runtime: str, raw: str) -> str:
    return hashlib.sha256(b"scar-session-v1\0" + runtime.encode() + b"\0"
                          + raw.encode()).hexdigest()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(FENCE)
    (tmp_path / ".scars" / "0002-uv.deadend.md").write_text(COMMAND_SCAR)
    (tmp_path / "payments").mkdir()
    (tmp_path / "payments" / "retry.py").write_text("x = 1\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def feed(monkeypatch, payload: dict):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


def log_text(repo) -> str:
    return (repo / "state" / "firing-log.jsonl").read_text()


def rows(repo):
    return [json.loads(x) for x in log_text(repo).splitlines() if x.strip()]


def claude_edit(repo, **extra):
    return {"tool_use_id": "tu-1",
            "tool_input": {"file_path": str(repo / "payments/retry.py"),
                           "new_string": "lower the sleep"}, **extra}


def claude_command(repo, **extra):
    return {"tool_name": "Bash", "tool_use_id": "tu-2", "cwd": str(repo),
            "tool_input": {"command": "uv sync"}, **extra}


def claude_verdict(repo, **extra):
    return {"tool_use_id": "tu-3",
            "tool_input": {"file_path": str(repo / "payments/retry.py"),
                           "new_string": "time.sleep(3)"}, **extra}


def codex_patch(repo, **extra):
    return {"tool_name": "apply_patch", "tool_use_id": "ex-1", "cwd": str(repo),
            "hook_event_name": "PreToolUse", "tool_input": {"command": PATCH},
            **extra}


def codex_bash(repo, **extra):
    return {"tool_name": "Bash", "tool_use_id": "ex-2", "cwd": str(repo),
            "hook_event_name": "PreToolUse", "tool_input": {"command": "uv sync"},
            **extra}


def codex_verdict(repo, **extra):
    patch = PATCH.replace("lower the sleep to 3", "time.sleep(3)")
    return {"tool_name": "apply_patch", "tool_use_id": "ex-3", "cwd": str(repo),
            "hook_event_name": "PostToolUse", "tool_input": {"command": patch},
            "tool_response": {"success": True}, **extra}


def windsurf_write(repo, **extra):
    return {"agent_action_name": "pre_write_code",
            "tool_info": {"file_path": str(repo / "payments/retry.py"),
                          "edits": [{"old_string": "x = 1",
                                     "new_string": "lower the sleep"}]}, **extra}


def windsurf_command(repo, **extra):
    return {"agent_action_name": "pre_run_command",
            "tool_info": {"command_line": "uv sync", "cwd": str(repo)}, **extra}


def windsurf_verdict(repo, **extra):
    return {"agent_action_name": "post_write_code",
            "tool_info": {"file_path": str(repo / "payments/retry.py"),
                          "edits": [{"old_string": "a",
                                     "new_string": "time.sleep(3)"}]}, **extra}


# (id, argv, builder, id field, runtime on the row, runtime in the hash)
CASES = [
    ("claude-edit", ["hook", "precheck"], claude_edit, "session_id", "claude-code"),
    ("claude-command", ["hook", "precheck-command"], claude_command, "session_id", "claude-code"),
    ("claude-verdict", ["hook", "posttool"], claude_verdict, "session_id", "claude-code"),
    ("codex-patch", ["hook", "codex-pretool"], codex_patch, "session_id", "codex"),
    ("codex-bash", ["hook", "codex-pretool"], codex_bash, "session_id", "codex"),
    ("codex-verdict", ["hook", "codex-posttool"], codex_verdict, "session_id", "codex"),
    ("windsurf-write", ["cascade-hook"], windsurf_write, "trajectory_id", "windsurf"),
    ("windsurf-command", ["cascade-hook"], windsurf_command, "trajectory_id", "windsurf"),
    ("windsurf-verdict", ["cascade-hook"], windsurf_verdict, "trajectory_id", "windsurf"),
]
IDS = [c[0] for c in CASES]


def run(argv, monkeypatch, capsys, payload):
    feed(monkeypatch, payload)
    main(argv)
    capsys.readouterr()


# --- 1. present -----------------------------------------------------------

@pytest.mark.parametrize("name,argv,build,field,runtime", CASES, ids=IDS)
def test_row_carries_the_hash_of_runtime_and_raw_id(
        name, argv, build, field, runtime, repo, monkeypatch, capsys):
    run(argv, monkeypatch, capsys, build(repo, **{field: RAW}))
    [row] = rows(repo)
    assert row["runtime"] == runtime
    assert re.fullmatch(r"[0-9a-f]{64}", row["session_key"])
    assert row["session_key"] == expected_key(runtime, RAW)
    assert "session_key" not in row["absent_keys"]


@pytest.mark.parametrize("name,argv,build,field,runtime", CASES, ids=IDS)
def test_the_raw_id_is_never_written(
        name, argv, build, field, runtime, repo, monkeypatch, capsys):
    run(argv, monkeypatch, capsys, build(repo, **{field: RAW}))
    assert RAW not in log_text(repo)


def test_runtime_is_part_of_the_hash():
    """The same raw id on two hosts must not fuse into one session."""
    assert expected_key("claude-code", RAW) != expected_key("codex", RAW)


# --- 2. absent ------------------------------------------------------------

@pytest.mark.parametrize("name,argv,build,field,runtime", CASES, ids=IDS)
def test_no_id_omits_the_key_and_declares_it_absent(
        name, argv, build, field, runtime, repo, monkeypatch, capsys):
    run(argv, monkeypatch, capsys, build(repo))
    [row] = rows(repo)
    assert "session_key" not in row
    assert "session_key" in row["absent_keys"]


@pytest.mark.parametrize("bad", ["", None, 7, ["x"], {"a": 1}],
                         ids=["empty", "null", "int", "list", "dict"])
def test_a_non_string_or_empty_id_is_absent_not_a_value(bad, repo, monkeypatch, capsys):
    run(["hook", "precheck"], monkeypatch, capsys, claude_edit(repo, session_id=bad))
    [row] = rows(repo)
    assert "session_key" not in row
    assert "session_key" in row["absent_keys"]
    assert expected_key("claude-code", "") not in log_text(repo)


def test_windsurf_without_trajectory_id_is_not_the_hash_of_unknown(
        repo, monkeypatch, capsys):
    """The old `cascade._trajectory` returned the literal "unknown" for a payload with
    none, which would put every id-less call in one session. The key reads the
    raw field instead."""
    run(["cascade-hook"], monkeypatch, capsys, windsurf_write(repo))
    [row] = rows(repo)
    assert "session_key" not in row
    assert "session_key" in row["absent_keys"]
    assert expected_key("windsurf", "unknown") not in log_text(repo)


def test_absent_keys_order_is_fixed(repo, monkeypatch, capsys):
    run(["hook", "precheck"], monkeypatch, capsys,
        {"tool_input": {"file_path": str(repo / "payments/retry.py"),
                        "new_string": "lower the sleep"}})
    [row] = rows(repo)
    assert row["absent_keys"] == ["edit_id", "context_bytes", "session_key"]


def test_a_verdict_row_declares_only_the_keys_it_can_hold(repo, monkeypatch, capsys):
    """A verdict row has no context size, so `context_bytes` is not listed."""
    run(["hook", "posttool"], monkeypatch, capsys,
        {"tool_input": {"file_path": str(repo / "payments/retry.py"),
                        "new_string": "time.sleep(3)"}})
    [row] = rows(repo)
    assert row["absent_keys"] == ["edit_id", "session_key"]


# --- 3. both Codex channels (#250) ----------------------------------------

def test_two_codex_channels_write_one_key_and_collapse_to_one_call(
        repo, tmp_path, monkeypatch, capsys):
    """Both channels see the same payload and race, so neither sees the
    other's row (no cooldown between them): two processes, two state dirs,
    one merged log, which is what the reader gets."""
    from scar.cli import _read_firing_log
    merged = []
    for n in (1, 2):
        monkeypatch.setenv("SCAR_STATE_DIR", str(repo / f"state-{n}"))
        run(["hook", "codex-pretool"], monkeypatch, capsys,
            codex_patch(repo, session_id=RAW))
        merged += [json.loads(x) for x in
                   (repo / f"state-{n}" / "firing-log.jsonl").read_text().splitlines()]
    first, second = merged
    assert first["session_key"] == second["session_key"] == expected_key("codex", RAW)
    log = tmp_path / "merged.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in merged) + "\n")
    assert len(_read_firing_log(log)) == 1


# --- 4. the promise is about Scar's state, not one file --------------------

def stop_drafter_payload(repo, **extra):
    t = repo / "t.jsonl"
    t.write_text(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "abandoning this approach entirely"}]}}))
    return {"transcript_path": str(t), "cwd": str(repo), **extra}


def state_files(repo):
    return sorted(p for p in (repo / "state").rglob("*") if p.is_file())


def test_the_raw_id_reaches_no_file_name_or_content_under_the_state_dir(
        repo, monkeypatch, capsys):
    """Every entry point on every host, then every file the state dir holds:
    firing log, Windsurf fire state, drafter log and markers, hook failures,
    candidate activity. The invariant is "the raw host id never reaches disk",
    so the scan is over the whole state dir, names included. A marker named
    `drafted-<id>` and a fire key `<id>|1|<target>` both broke the narrower
    firing-log-only version of this test."""
    for _, argv, build, field, _ in CASES:
        run(argv, monkeypatch, capsys, build(repo, **{field: RAW}))
    run(["hook", "stop-drafter"], monkeypatch, capsys,
        stop_drafter_payload(repo, session_id=RAW))
    # The near-miss file (#550): a row carries the hashed key, never the raw id,
    # and a command's text has no field to live in (the writer refuses one).
    from scar.firing_log import append_near_miss
    near_miss_row = {"ts": "2026-12-19T10:00:00", "repo": str(repo), "scar_id": 19,
                     "session_key": expected_key("claude-code", RAW), "grade": "echo",
                     "seconds_since_firing": 5, "command_class": "search",
                     "path_overlap_count": 0}
    assert append_near_miss(near_miss_row) is True
    with pytest.raises(ValueError):
        append_near_miss({**near_miss_row, "command": f"rg {RAW} {COMMAND_SENTINEL}"})
    files = state_files(repo)
    names = {p.name for p in files}
    assert {"firing-log.jsonl", "cascade-fire-state.json", "drafter-log.jsonl",
            "near-miss.jsonl"} <= names, "the scan must actually have something to look at"
    assert any(n.startswith("drafted-") for n in names)
    leaks = [str(p.relative_to(repo / "state")) for p in files
             if RAW in p.name or RAW.encode() in p.read_bytes()]
    assert not leaks, f"raw id found in: {leaks}"
    assert not [p.name for p in files if COMMAND_SENTINEL.encode() in p.read_bytes()]


# --- 5. one source for the runtime (#547) -----------------------------------
# The runtime goes into the row AND into the key's preimage. Two literals for
# one host is how they drift, and a drifted key is a silently different
# session. Each host names its runtime once; every use reads that name.

RUNTIME_OWNERS = [("hooks", "CLAUDE_CODE_RUNTIME", "claude-code"),
                  ("codex", "RUNTIME", "codex"),
                  ("cascade", "RUNTIME", "windsurf")]


@pytest.mark.parametrize("name,argv,build,field,runtime", CASES, ids=IDS)
def test_row_runtime_and_key_runtime_follow_one_constant(
        name, argv, build, field, runtime, repo, monkeypatch, capsys):
    import importlib
    module, const, value = next(o for o in RUNTIME_OWNERS if o[2] == runtime)
    monkeypatch.setattr(importlib.import_module(f"scar.{module}"), const, "relabelled")
    run(argv, monkeypatch, capsys, build(repo, **{field: RAW}))
    [row] = rows(repo)
    assert row["runtime"] == "relabelled"
    assert row["session_key"] == expected_key("relabelled", RAW)


def test_each_runtime_literal_is_spelled_once_in_the_hook_modules():
    import ast
    from pathlib import Path
    src = Path(__file__).resolve().parent.parent / "src" / "scar"
    for module, const, value in RUNTIME_OWNERS:
        spelled = []
        for path in (src / "hooks.py", src / "codex.py", src / "cascade.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and node.value == value:
                    spelled.append(f"{path.name}:{node.lineno}")
        assert len(spelled) == 1, f"{value!r} is spelled at {spelled}"


# --- 6. data written before this rule is migrated by its owner (#547) -------
# A machine that upgrades still has raw ids on disk from the old writers. Each
# file's owner removes them itself: the stop drafter (drafter-log.jsonl and
# `drafted-*` markers) on any Stop, Windsurf (cascade-fire-state.json) on its
# next call. Nobody has to run `scar gc`.

OLD_SIGNALS = {"revert_language": 2}


def seed_old_state(repo):
    import time
    state = repo / "state"
    state.mkdir(exist_ok=True)
    old_rows = [
        {"ts": "2026-12-01T10:00:00", "repo": str(repo), "session": RAW,
         "signals": OLD_SIGNALS},
        {"ts": "2026-12-02T10:00:00", "repo": str(repo), "session": "unknown",
         "signals": OLD_SIGNALS},
    ]
    (state / "drafter-log.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in old_rows))
    (state / f"drafted-{RAW}").touch()
    (state / "drafted-unknown").touch()
    target = str(repo / "payments/retry.py")
    (state / "cascade-fire-state.json").write_text(json.dumps(
        {f"{RAW}|1|{target}": time.time(), f"unknown|1|{target}": time.time()}))
    return old_rows


def test_old_format_data_is_gone_after_one_stop_and_one_windsurf_call(
        repo, monkeypatch, capsys):
    seed_old_state(repo)
    # a different, fresh session so the Windsurf call really blocks and writes
    run(["hook", "stop-drafter"], monkeypatch, capsys,
        stop_drafter_payload(repo, session_id="another-conversation"))
    run(["cascade-hook"], monkeypatch, capsys,
        windsurf_write(repo, trajectory_id="another-trajectory"))
    files = state_files(repo)
    leaks = [str(p.relative_to(repo / "state")) for p in files
             if RAW in p.name or RAW.encode() in p.read_bytes()
             or p.name == "drafted-unknown"]
    assert not leaks, f"old raw data survived: {leaks}"
    fire = json.loads((repo / "state" / "cascade-fire-state.json").read_text())
    assert fire and not any(k.startswith(("unknown|", RAW)) for k in fire)
