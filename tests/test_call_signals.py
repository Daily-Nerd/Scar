"""Per-call signals on every firing row (#310).

`edit_id` and `context_bytes` are what the host told us about ONE call. Each
adapter used to pass them as optional writer kwargs, so an adapter that never
looked (Windsurf, and the shared command path for `context_bytes`) wrote rows
byte-identical to an adapter whose host genuinely had nothing to give.

Two guarantees are pinned here:

1. The writers cannot be called without a declaration. Forgetting is a
   TypeError, not a quietly thinner row.
2. Every row says which per-call keys were looked for and not supplied, in
   `absent_keys`. A missing `edit_id` on a row that lists it is a host fact; a
   missing `edit_id` on a row WITHOUT `absent_keys` predates the field.
"""

from __future__ import annotations

import inspect
import io
import json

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


@pytest.fixture
def transcript(repo):
    t = repo / "t.jsonl"
    t.write_text("x" * 321)
    return t


def feed(monkeypatch, payload: dict):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


def rows(repo):
    path = repo / "state" / "firing-log.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


# --- 1. the declaration is required ---------------------------------------

@pytest.mark.parametrize("writer", ["_log_firing", "_log_violation_firing"])
def test_row_writers_require_the_per_call_declaration(writer):
    """The class fix. An adapter that does not pass `signals` cannot write a
    row at all, so a new runtime cannot silently omit the correlation key."""
    from scar import hooks
    param = inspect.signature(getattr(hooks, writer)).parameters["signals"]
    assert param.default is inspect.Parameter.empty
    assert param.kind is inspect.Parameter.KEYWORD_ONLY


# --- 2. Windsurf: the host supplies neither, and the row says so ----------

def test_windsurf_pre_write_row_declares_both_keys_absent(repo, monkeypatch, capsys):
    from scar import cascade
    feed(monkeypatch, {"agent_action_name": "pre_write_code",
                       "trajectory_id": "t1", "execution_id": "turn-1",
                       "tool_info": {"file_path": str(repo / "payments/retry.py"),
                                     "edits": [{"old_string": "x = 1",
                                                "new_string": "lower the sleep"}]}})
    assert main(["cascade-hook"]) == cascade.BLOCK_EXIT
    capsys.readouterr()
    [row] = rows(repo)
    assert row["runtime"] == "windsurf"
    assert row["absent_keys"] == ["edit_id", "context_bytes"]
    # execution_id is one agent TURN, not one call: two edits in a turn would
    # share it and call_identity would merge them. It must never stand in.
    assert "edit_id" not in row
    assert "context_bytes" not in row


def test_windsurf_command_row_declares_both_keys_absent(repo, monkeypatch, capsys):
    from scar import cascade
    feed(monkeypatch, {"agent_action_name": "pre_run_command", "trajectory_id": "t1",
                       "tool_info": {"command_line": "uv sync", "cwd": str(repo)}})
    assert main(["cascade-hook"]) == cascade.BLOCK_EXIT
    capsys.readouterr()
    [row] = rows(repo)
    assert row["anchor_kind"] == "command"
    assert row["absent_keys"] == ["edit_id", "context_bytes"]


def test_windsurf_verdict_row_declares_edit_id_absent(repo, monkeypatch, capsys):
    feed(monkeypatch, {"agent_action_name": "post_write_code", "trajectory_id": "t1",
                       "tool_info": {"file_path": str(repo / "payments/retry.py"),
                                     "edits": [{"old_string": "a",
                                                "new_string": "time.sleep(9)"}]}})
    assert main(["cascade-hook"]) == 0
    capsys.readouterr()
    [row] = rows(repo)
    assert row["verdict_observed"] is True
    assert row["absent_keys"] == ["edit_id"]


# --- 3. hosts that supply both say nothing is absent ----------------------

def test_claude_code_edit_row_has_nothing_absent(repo, transcript, monkeypatch, capsys):
    feed(monkeypatch, {"session_id": "s1", "tool_use_id": "tu-1", "transcript_path": str(transcript),
                       "tool_input": {"file_path": str(repo / "payments/retry.py"),
                                      "new_string": "lower the sleep"}})
    assert main(["hook", "precheck"]) == 0
    capsys.readouterr()
    [row] = rows(repo)
    assert row["edit_id"] == "tu-1"
    assert row["context_bytes"] == 321
    assert row["absent_keys"] == []


def test_claude_code_command_row_carries_context_bytes(repo, transcript, monkeypatch, capsys):
    """Sibling of #310 in the shared command path: Claude Code hands over a
    transcript on Bash too, and the row dropped it because the writer let the
    caller not ask."""
    feed(monkeypatch, {"session_id": "s1", "tool_name": "Bash", "tool_use_id": "tu-2", "cwd": str(repo),
                       "transcript_path": str(transcript),
                       "tool_input": {"command": "uv sync"}})
    assert main(["hook", "precheck-command"]) == 0
    capsys.readouterr()
    [row] = rows(repo)
    assert row["edit_id"] == "tu-2"
    assert row["context_bytes"] == 321
    assert row["absent_keys"] == []


def test_codex_command_row_carries_context_bytes(repo, transcript, monkeypatch, capsys):
    feed(monkeypatch, {"session_id": "s1", "tool_name": "Bash", "tool_use_id": "exec-1", "cwd": str(repo),
                       "transcript_path": str(transcript),
                       "hook_event_name": "PreToolUse",
                       "tool_input": {"command": "uv sync"}})
    assert main(["hook", "codex-pretool"]) == 0
    capsys.readouterr()
    [row] = rows(repo)
    assert row["runtime"] == "codex"
    assert row["context_bytes"] == 321
    assert row["absent_keys"] == []


def test_claude_code_verdict_row_has_nothing_absent(repo, monkeypatch, capsys):
    feed(monkeypatch, {"session_id": "s1", "tool_use_id": "tu-3",
                       "tool_input": {"file_path": str(repo / "payments/retry.py"),
                                      "new_string": "time.sleep(9)"}})
    assert main(["hook", "posttool"]) == 0
    capsys.readouterr()
    [row] = rows(repo)
    assert row["edit_id"] == "tu-3"
    assert row["absent_keys"] == []


def test_host_without_a_transcript_lists_only_context_bytes(repo, monkeypatch, capsys):
    feed(monkeypatch, {"session_id": "s1", "tool_use_id": "tu-4",
                       "tool_input": {"file_path": str(repo / "payments/retry.py"),
                                      "new_string": "lower the sleep"}})
    assert main(["hook", "precheck"]) == 0
    capsys.readouterr()
    [row] = rows(repo)
    assert row["absent_keys"] == ["context_bytes"]
