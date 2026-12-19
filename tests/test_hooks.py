"""Hook subcommands: harness payload on stdin -> hook JSON on stdout.

These replace the three standalone hook scripts; behavior parity is the
contract, single library code path is the point.
"""

import io
import json
import tempfile
import time
from pathlib import Path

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
evidence:
  - commit: aaa1111
status: active
---

Do not lower the sleep.
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-vendor.fence.md").write_text(FENCE)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def feed(monkeypatch, payload: dict):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


def out_json(capsys):
    out = capsys.readouterr().out.strip()
    return json.loads(out) if out else None


# --- precheck (PreToolUse) ---

def test_precheck_injects_matching_scar(repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep is 7s" in ctx


def test_precheck_silent_outside_scars_repo(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    feed(monkeypatch, {"tool_input": {"file_path": str(tmp_path / "x.py"),
                                      "new_string": "y"}})
    assert main(["hook", "precheck"]) == 0
    assert out_json(capsys) is None


def test_precheck_warns_on_unparseable_scar(repo, monkeypatch, capsys):
    (repo / ".scars" / "0002-bad.fence.md").write_text("# no frontmatter\n")
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "x.py"),
                                      "new_string": ""}})
    main(["hook", "precheck"])
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "0002-bad.fence.md" in ctx and "NEVER fire" in ctx


def test_precheck_never_crashes_on_garbage_stdin(repo, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json at all"))
    assert main(["hook", "precheck"]) == 0
    assert out_json(capsys) is None


VIOLATION_FENCE = r"""---
id: 9
type: fence
title: Sleep cap must stay under 6s
severity: critical
confidence: 0.9
created: 2026-06-09
authors: [mara]
anchors:
  - path: payments/
evidence:
  - commit: ddd4444
violation: "sleep\((?:[0-6])\)"
status: active
---

Do not lower the sleep.
"""


# --- posttool (PostToolUse violation tripwire) ---

def test_posttool_emits_warning_on_violation(repo, monkeypatch, capsys):
    (repo / ".scars" / "0009-sleep.fence.md").write_text(VIOLATION_FENCE)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "posttool"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep cap must stay under 6s" in ctx
    assert "this file now contains code matching this scar's violation pattern" in ctx
    assert "reconsider before proceeding" in ctx
    assert "scar why" in ctx


def test_posttool_detects_violation_in_multiedit(repo, monkeypatch, capsys):
    """MultiEdit sends `edits: [{old_string, new_string}, ...]` instead of a
    top-level new_string — found live: reading only the top-level key meant
    MultiEdit content was always empty and violations never tripped for it."""
    (repo / ".scars" / "0009-sleep.fence.md").write_text(VIOLATION_FENCE)
    feed(monkeypatch, {"tool_input": {
        "file_path": str(repo / "payments" / "retry.py"),
        "edits": [
            {"old_string": "x = 1", "new_string": "y = 2"},
            {"old_string": "z = 3", "new_string": "time.sleep(3)"},
        ]}})
    assert main(["hook", "posttool"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep cap must stay under 6s" in ctx


def test_posttool_fails_open_on_internal_error(repo, monkeypatch, capsys):
    """Parity with test_precheck_fails_open_on_internal_error: if the
    violation-finding path raises unexpectedly, posttool must fail OPEN —
    exit 0, no output — not propagate the exception."""
    import scar.hooks as hooks

    def boom(*a, **k):
        raise RuntimeError("simulated internal failure")

    monkeypatch.setattr(hooks, "find_violations", boom)
    (repo / ".scars" / "0009-sleep.fence.md").write_text(VIOLATION_FENCE)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "posttool"]) == 0        # clean exit, no raise
    assert out_json(capsys) is None               # nothing emitted


def test_posttool_silent_when_no_violation(repo, monkeypatch, capsys):
    (repo / ".scars" / "0009-sleep.fence.md").write_text(VIOLATION_FENCE)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(9)"}})
    assert main(["hook", "posttool"]) == 0
    assert out_json(capsys) is None


def test_posttool_logs_violation_record(repo, monkeypatch, capsys, tmp_path):
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    (repo / ".scars" / "0009-sleep.fence.md").write_text(VIOLATION_FENCE)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "posttool"]) == 0
    rec = json.loads((state / "firing-log.jsonl").read_text(encoding="utf-8").strip())
    assert rec["violation_ids"] == [9]
    assert rec["count"] == 1
    assert rec["repo"] == str(repo)
    assert "target" in rec and "ts" in rec


def test_posttool_never_crashes_on_garbage_stdin(repo, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json at all"))
    assert main(["hook", "posttool"]) == 0
    assert out_json(capsys) is None


def test_posttool_silent_outside_scars_repo(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    feed(monkeypatch, {"tool_input": {"file_path": str(tmp_path / "x.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "posttool"]) == 0
    assert out_json(capsys) is None


def test_hook_on_interactive_tty_explains_instead_of_hanging(repo, monkeypatch, capsys):
    """Found live: `scar hook precheck` in a terminal blocks forever waiting
    for stdin. A tty invocation must print a hint and exit immediately."""
    class FakeTty(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", FakeTty())
    assert main(["hook", "precheck"]) == 0
    out = capsys.readouterr().out
    assert "stdin" in out and "hookSpecificOutput" not in out


def test_session_notice_on_tty_hints_and_emits_nothing(repo, monkeypatch, capsys):
    """Found live: session-notice printed the hint THEN emitted JSON anyway
    via the cwd fallback. Tty means hint + stop — never mixed output."""
    class FakeTty(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", FakeTty())
    assert main(["hook", "session-notice"]) == 0
    out = capsys.readouterr().out
    assert "stdin" in out and "hookSpecificOutput" not in out


# --- session-notice (SessionStart) ---

def tmp_settings(monkeypatch, payload):
    """Point installer.SETTINGS at a throwaway settings.json. scar #2: the
    agent never reads or writes the real ~/.claude/settings.json in tests."""
    import json as _json
    from scar import installer
    path = Path(tempfile.mkdtemp()) / "settings.json"
    path.write_text(_json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(installer, "SETTINGS", path)
    return path


def test_session_notice_announces_convention_with_counts(repo, monkeypatch, capsys):
    feed(monkeypatch, {"cwd": str(repo)})
    assert main(["hook", "session-notice"]) == 0
    payload = out_json(capsys)
    assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    ctx = payload["hookSpecificOutput"]["additionalContext"]
    assert "1 active" in ctx and "template.md" in ctx and "candidates/" in ctx


def test_session_notice_warns_when_precheck_hook_is_missing(
        repo, monkeypatch, capsys):
    """#237 item 4: the surface a user actually sees every day. #236 left
    precheck uninstalled for a month and nothing said so — session-notice
    announces the convention, so it must not announce a contract the tool
    cannot keep."""
    from scar import installer
    settings = tmp_settings(monkeypatch, {"hooks": {"PreToolUse": [
        {"matcher": "Bash", "hooks": [{"type": "command",
                                       "command": "/bin/scar hook precheck-command"}]},
    ]}})
    assert settings.exists() and installer.SETTINGS == settings
    feed(monkeypatch, {"cwd": str(repo)})
    assert main(["hook", "session-notice"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "precheck" in ctx
    assert "scar hook install" in ctx


def test_session_notice_silent_about_hooks_when_precheck_present(
        repo, monkeypatch, capsys):
    tmp_settings(monkeypatch, {"hooks": {"PreToolUse": [
        {"matcher": "Edit|Write|MultiEdit|NotebookEdit",
         "hooks": [{"type": "command", "command": "/bin/scar hook precheck"}]},
    ]}})
    feed(monkeypatch, {"cwd": str(repo)})
    assert main(["hook", "session-notice"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "scar hook install" not in ctx


def test_session_notice_says_nothing_about_hooks_without_a_settings_file(
        repo, monkeypatch, capsys):
    """No settings file is not evidence of a broken install — the user may
    drive scar from another harness entirely. Absence stays silent."""
    from scar import installer
    monkeypatch.setattr(installer, "SETTINGS", repo / "nonexistent.json")
    feed(monkeypatch, {"cwd": str(repo)})
    assert main(["hook", "session-notice"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "scar hook install" not in ctx


def test_session_notice_silent_without_scars_dir(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    feed(monkeypatch, {"cwd": str(tmp_path)})
    assert main(["hook", "session-notice"]) == 0
    assert out_json(capsys) is None


# --- stop-drafter (Stop) ---

def transcript(tmp_path, lines):
    t = tmp_path / "t.jsonl"
    t.write_text("\n".join(json.dumps(x) for x in lines))
    return t


def test_stop_drafter_blocks_once_on_abandonment(repo, monkeypatch, capsys, tmp_path):
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    t = transcript(tmp_path, [
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "That failed, reverting to the original."}]}},
        {"type": "user", "message": {"content": [
            {"type": "text", "text": "yeah that broke, go back"}]}},
    ])
    feed(monkeypatch, {"session_id": "s1", "transcript_path": str(t), "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    payload = out_json(capsys)
    assert payload["decision"] == "block"
    assert "candidates" in payload["reason"] and "template.md" in payload["reason"]
    # second stop in same session: marker prevents refire
    feed(monkeypatch, {"session_id": "s1", "transcript_path": str(t), "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    assert out_json(capsys) is None


def test_fp_log_path_lives_in_state_dir_keyed_by_repo(tmp_path, monkeypatch):
    """#341: the false-positive log is per-machine state, so it lives in the
    state dir, one file per repo, keyed the way draft-check keys its markers
    (sha1 of the resolved repo path). Resolving the path creates nothing."""
    import hashlib

    from scar.hooks import fp_log_path
    from scar.store import ScarStore

    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    a = ScarStore(root=tmp_path / "a", scars_dir=tmp_path / "a" / ".scars")
    b = ScarStore(root=tmp_path / "b", scars_dir=tmp_path / "b" / ".scars")

    path = fp_log_path(a)
    key = hashlib.sha1(str((tmp_path / "a").resolve()).encode("utf-8")).hexdigest()
    assert path == state / f"fp-log-{key}.txt"
    assert path.is_absolute()
    assert fp_log_path(b) != path
    assert not state.exists()


def test_repo_key_falls_back_to_raw_path_when_resolve_fails(tmp_path, monkeypatch):
    """repo_key never raises: a path that cannot be resolved hashes as given."""
    import hashlib

    from scar.hooks import repo_key

    def boom(self, *a, **k):
        raise OSError("cannot resolve")

    monkeypatch.setattr(Path, "resolve", boom)
    repo = tmp_path / "r"
    assert repo_key(repo) == hashlib.sha1(str(repo).encode("utf-8")).hexdigest()


def test_stop_drafter_points_fp_branch_at_state_dir_log(repo, monkeypatch, capsys, tmp_path):
    """#341: the prompt names the absolute state-dir path, never the old
    in-repo candidates/fp-log.txt."""
    from scar.hooks import fp_log_path
    from scar.store import ScarStore

    t = transcript(tmp_path, [
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "That failed, reverting to the original."}]}},
    ])
    feed(monkeypatch, {"session_id": "s341", "transcript_path": str(t), "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    reason = out_json(capsys)["reason"]
    expected = fp_log_path(ScarStore.discover(repo))
    assert expected.is_absolute()
    assert str(expected) in reason
    assert "candidates/fp-log.txt" not in reason


def test_stop_drafter_respects_stop_hook_active(repo, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    feed(monkeypatch, {"stop_hook_active": True, "session_id": "s2",
                       "transcript_path": "/nonexistent", "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    assert out_json(capsys) is None


def test_stop_drafter_silent_on_calm_session(repo, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    t = transcript(tmp_path, [
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Implemented the feature, tests pass."}]}},
    ])
    feed(monkeypatch, {"session_id": "s3", "transcript_path": str(t), "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    assert out_json(capsys) is None


def test_stop_drafter_silent_on_error_storm_without_revert(repo, monkeypatch, capsys, tmp_path):
    """Gate 0.4 FP pattern: tool errors + edit thrash are normal debugging,
    not abandonment (3 of 4 field FPs entered through this path)."""
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    lines = [{"type": "assistant", "message": {"content": [
        {"type": "tool_result", "is_error": True}]}} for _ in range(6)]
    lines += [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Edit",
         "input": {"file_path": "src/thing.py"}}]}} for _ in range(5)]
    t = transcript(tmp_path, lines)
    feed(monkeypatch, {"session_id": "s5", "transcript_path": str(t), "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    assert out_json(capsys) is None


def test_stop_drafter_silent_on_user_corrections_alone(repo, monkeypatch, capsys, tmp_path):
    """Gate 0.4 FP pattern: user corrections without assistant revert language
    were policy denials and cwd misses, not abandoned approaches."""
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    t = transcript(tmp_path, [
        {"type": "user", "message": {"content": [
            {"type": "text", "text": "that doesn't work"}]}},
        {"type": "user", "message": {"content": [
            {"type": "text", "text": "still broken, try again"}]}},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Fixed — the path was wrong, corrected it."}]}},
    ])
    feed(monkeypatch, {"session_id": "s6", "transcript_path": str(t), "cwd": str(repo)})
    assert main(["hook", "stop-drafter"]) == 0
    assert out_json(capsys) is None


def test_stop_drafter_logs_firing(repo, monkeypatch, capsys, tmp_path):
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    t = transcript(tmp_path, [
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "abandoning this approach entirely"}]}},
    ])
    feed(monkeypatch, {"session_id": "s4", "transcript_path": str(t), "cwd": str(repo)})
    main(["hook", "stop-drafter"])
    log = (state / "drafter-log.jsonl").read_text()
    # The row carries the hashed session key, never the raw id (#547).
    from scar.hooks import hash_session_key
    assert "revert_language" in log and '"s4"' not in log
    assert json.loads(log)["session_key"] == hash_session_key("claude-code", "s4")


# --- firing log (#106) ---

def test_precheck_logs_firing_when_scars_fire(repo, monkeypatch, capsys, tmp_path):
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0
    rec = json.loads((state / "firing-log.jsonl").read_text(encoding="utf-8").strip())
    assert rec["scar_ids"] == [1]
    assert rec["count"] == 1
    assert rec["repo"] == str(repo)
    assert "target" in rec and "ts" in rec


def test_precheck_logs_nothing_when_no_scars_fire(repo, monkeypatch, capsys, tmp_path):
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "unrelated" / "x.py"),
                                      "new_string": "pass"}})
    assert main(["hook", "precheck"]) == 0
    assert not (state / "firing-log.jsonl").exists()


def test_precheck_log_write_failure_fails_open(repo, monkeypatch, capsys, tmp_path):
    """#91: a broken log destination must never raise out of precheck or block
    the injection itself. SCAR_STATE_DIR points at a plain FILE (not a dir),
    so mkdir()-ing the log's parent fails with a real OSError."""
    state_stub = tmp_path / "not_a_dir"
    state_stub.write_text("blocker")
    monkeypatch.setenv("SCAR_STATE_DIR", str(state_stub))
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0        # no raise
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep is 7s" in ctx                    # injection still succeeds


def test_precheck_fails_open_on_internal_error(repo, monkeypatch, capsys):
    """#91.6: precheck must honor the never-fail contract. If the ranking/render
    path raises unexpectedly, it must fail OPEN — inject nothing, exit 0 — not
    propagate the exception and break the agent's edit."""
    import scar.hooks as hooks

    def boom(*a, **k):
        raise RuntimeError("simulated internal failure")

    monkeypatch.setattr(hooks, "rank_and_census_for_edit", boom)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0        # clean exit, no raise
    assert out_json(capsys) is None               # nothing injected


# --- precheck tiering (precision engine) ---

PATTERNED_FENCE = FENCE.replace(
    "anchors:\n  - path: payments/",
    'anchors:\n  - path: payments/\n  - pattern: "lower.{0,10}sleep"')


def test_path_only_match_demotes_to_one_liner(repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "x = 1"}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep is 7s" in ctx                      # label line stays visible
    assert "path-only match" in ctx                  # demotion reason shown
    assert "Do not lower the sleep." not in ctx      # body demoted away


def test_content_pattern_match_gets_full_body(repo, monkeypatch, capsys):
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "lower the sleep to 3"}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Do not lower the sleep." in ctx          # full body present


def test_content_pattern_match_in_multiedit_gets_full_body(repo, monkeypatch, capsys):
    """MultiEdit-shaped payload: content signal lives in edits[].new_string,
    not a top-level new_string — must still earn the full-body tier, not the
    path-only demotion."""
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    feed(monkeypatch, {"tool_input": {
        "file_path": str(repo / "payments" / "retry.py"),
        "edits": [
            {"old_string": "a", "new_string": "b"},
            {"old_string": "c", "new_string": "lower the sleep to 3"},
        ]}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Do not lower the sleep." in ctx          # full body present


def test_firing_log_records_demoted_ids(repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "x = 1"}})
    assert main(["hook", "precheck"]) == 0
    log = (repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()
    rec = json.loads(log[-1])
    assert rec["demoted_ids"] == [1]
    assert rec["scar_ids"] == [1]


def test_firing_log_records_path_only_demotion_reason(repo, monkeypatch, capsys):
    """#284: `demoted_ids` alone collapses two opposite facts. A path-only
    demotion means the anchor proved the FILE was in scope and nothing about
    the edit matched — the weak signal. The reason must reach the log, keyed
    by scar id, or a precision reader cannot tell it from a strong match that
    was merely suppressed for repetition."""
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "x = 1"}})
    assert main(["hook", "precheck"]) == 0
    log = (repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()
    rec = json.loads(log[-1])
    assert rec["demoted_ids"] == [1]
    assert rec["demotion_reasons"] == {"1": "path-only"}


def test_precheck_records_the_census_before_top_k_truncates(repo, monkeypatch, capsys):
    """Five path-anchored scars on payments/, one of them with a content
    pattern that hits. top_k keeps three; the row must still say five matched,
    one on content, four on path alone."""
    for i in range(2, 6):
        (repo / ".scars" / f"000{i}-x{i}.fence.md").write_text(
            SECOND_FENCE.replace("id: 2", f"id: {i}").replace("Retry needs backoff", f"S{i}"))
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "lower the sleep to 3"}})
    assert main(["hook", "precheck"]) == 0
    rec = json.loads((repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()[-1])
    assert rec["count"] == 3
    assert rec["matched"] == {"total": 5, "content": 1, "path_only": 4}


def test_log_firing_records_empty_demotion_reasons_rather_than_omitting_them(
        tmp_path, monkeypatch):
    """`demotion_reasons: {}` means 'nothing was demoted'. A MISSING key means
    'this row predates the field', and a reader must count those demotions as
    UNKNOWN reason — never as path-only, which is the flattering reading for a
    precision metric (#266 convention)."""
    from scar.hooks import NO_CALL_SIGNALS, _log_firing
    from scar.store import ScarStore, init_scars

    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    init_scars(tmp_path)
    store = ScarStore.discover(tmp_path)

    _log_firing(store, "src/a.py", [_scar_obj(1)], signals=NO_CALL_SIGNALS)

    rec = json.loads((tmp_path / "state" / "firing-log.jsonl").read_text().strip())
    assert rec["demoted_ids"] == []
    assert rec["demotion_reasons"] == {}


# --- repetition collapse (4h cooldown) ---

SECOND_FENCE = """\
---
id: 2
type: fence
title: Retry needs backoff
severity: critical
confidence: 0.9
created: 2026-06-09
authors: [mara]
anchors:
  - path: payments/
evidence:
  - commit: bbb2222
status: active
---

Do not retry without backoff.
"""


def _precheck_ctx(repo, monkeypatch, capsys, new_string):
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": new_string}})
    assert main(["hook", "precheck"]) == 0
    return out_json(capsys)["hookSpecificOutput"]["additionalContext"]


def test_recent_full_body_showing_collapses_to_one_liner(repo, monkeypatch, capsys):
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    first = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    assert "Do not lower the sleep." in first        # first: full body
    second = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    assert "Sleep is 7s" in second                   # still visible
    assert "already shown" in second                 # collapse reason
    assert "Do not lower the sleep." not in second   # body collapsed


def test_firing_log_records_cooldown_demotion_reason(repo, monkeypatch, capsys):
    """#284, the other half: a cooldown demotion matched the edit CONTENT and
    was collapsed only to avoid repeating itself. Strong signal. It must be
    recorded as `cooldown`, distinct from a path-only miss, or the two
    serialize identically and a precision reader cannot decide."""
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")   # full body
    _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")   # collapses
    log = (repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()
    rec = json.loads(log[-1])
    assert rec["demoted_ids"] == [1]
    assert rec["demotion_reasons"] == {"1": "cooldown"}


def _write_log_line(repo, ts, scar_ids, demoted_ids):
    state = repo / "state"
    state.mkdir(parents=True, exist_ok=True)
    rec = {"ts": ts, "repo": str(repo),
           "target": str(repo / "payments" / "retry.py"),
           "scar_ids": scar_ids, "count": len(scar_ids),
           "demoted_ids": demoted_ids}
    with open(state / "firing-log.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


def test_stale_showing_does_not_collapse(repo, monkeypatch, capsys):
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    stale = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 5 * 3600))
    _write_log_line(repo, stale, [1], [])
    ctx = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    assert "Do not lower the sleep." in ctx          # 5h old — outside window


def test_demoted_showing_does_not_suppress_later_content_match(repo, monkeypatch, capsys):
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    fresh = time.strftime("%Y-%m-%dT%H:%M:%S")
    _write_log_line(repo, fresh, [1], [1])           # shown only as one-liner
    ctx = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    assert "Do not lower the sleep." in ctx          # one-liner != seen body


def test_malformed_firing_log_timestamp_does_not_abort_precheck(repo, monkeypatch, capsys):
    """If a firing-log line has ts=null or non-string ts, _recently_fired must
    skip that record (not abort with TypeError), so precheck still injects scars."""
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    # Write a malformed log line with ts=None
    state = repo / "state"
    state.mkdir(parents=True, exist_ok=True)
    rec = {"ts": None, "repo": str(repo),
           "target": str(repo / "payments" / "retry.py"),
           "scar_ids": [1], "count": 1, "demoted_ids": []}
    with open(state / "firing-log.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    # Run precheck with a content-signal match
    ctx = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    # The full body must still be injected (not suppressed by the TypeError)
    assert "Do not lower the sleep." in ctx


def test_non_dict_firing_log_line_does_not_abort_precheck(repo, monkeypatch, capsys):
    """A firing-log line that is syntactically valid JSON but not a dict (bare
    `null` or `[]`) parses fine via json.loads, but rec.get("repo") then raises
    AttributeError (None/list has no .get). That exception escapes the narrow
    per-step except clauses in _recently_fired, propagates into precheck()'s
    outer `except Exception: return 0`, and fails precheck open (injects
    nothing) — permanently, since the bad line never leaves the log. Each
    per-line iteration must be guarded so one malformed line is skipped, not
    fatal."""
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    state = repo / "state"
    state.mkdir(parents=True, exist_ok=True)
    with open(state / "firing-log.jsonl", "a", encoding="utf-8") as fh:
        fh.write("null\n")
        fh.write("[]\n")
    ctx = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    assert "Do not lower the sleep." in ctx


def test_mixed_full_and_demoted_showing_logs_strict_subset(repo, monkeypatch, capsys):
    (repo / ".scars" / "0001-vendor.fence.md").write_text(PATTERNED_FENCE)
    (repo / ".scars" / "0002-retry.fence.md").write_text(SECOND_FENCE)
    ctx = _precheck_ctx(repo, monkeypatch, capsys, "lower the sleep to 3")
    assert "Do not lower the sleep." in ctx           # scar 1: content signal, full body
    assert "Retry needs backoff" in ctx               # scar 2: label visible
    assert "Do not retry without backoff." not in ctx  # scar 2: body demoted (path-only)
    log = (repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()
    rec = json.loads(log[-1])
    assert rec["scar_ids"] == [1, 2]
    assert rec["demoted_ids"] == [2]
    assert set(rec["demoted_ids"]) < set(rec["scar_ids"])


# --- precheck-command (PreToolUse Bash, #175) ---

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
def command_repo(repo):
    (repo / ".scars" / "0002-uv-sync.deadend.md").write_text(COMMAND_SCAR)
    return repo


def test_precheck_command_injects_on_matching_command(command_repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"command": "uv sync"},
                       "cwd": str(command_repo)})
    assert main(["hook", "precheck-command"]) == 0
    out = out_json(capsys)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "uv sync" in ctx and "extras" in ctx
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"


def test_precheck_command_silent_on_innocent_command(command_repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"command": "uv sync --all-extras"},
                       "cwd": str(command_repo)})
    assert main(["hook", "precheck-command"]) == 0
    assert out_json(capsys) is None


def test_precheck_command_logs_firing(command_repo, monkeypatch, capsys, tmp_path):
    feed(monkeypatch, {"tool_input": {"command": "uv sync"},
                       "cwd": str(command_repo)})
    main(["hook", "precheck-command"])
    log = (command_repo / "state" / "firing-log.jsonl").read_text()
    rec = json.loads(log.strip().splitlines()[-1])
    assert rec["scar_ids"] == [2]
    assert rec["target"] == "uv sync"


def test_precheck_command_silent_outside_scar_repo(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(tmp_path)})
    assert main(["hook", "precheck-command"]) == 0
    assert out_json(capsys) is None


def test_precheck_command_collapses_repeat_within_cooldown(command_repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(command_repo)})
    main(["hook", "precheck-command"])
    capsys.readouterr()
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(command_repo)})
    main(["hook", "precheck-command"])
    out = out_json(capsys)
    # second showing within 4h demotes to a one-liner, never a full body
    assert out is None or "already shown" in str(out)


def test_precheck_command_records_cooldown_demotion_reason(command_repo, monkeypatch, capsys):
    """#284 on the command path. A command anchor has no path-only case, so
    every demotion here is a cooldown, and the row must say so rather than
    leaving the reader to guess from which hook wrote it."""
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(command_repo)})
    main(["hook", "precheck-command"])
    capsys.readouterr()
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(command_repo)})
    main(["hook", "precheck-command"])
    log = (command_repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()
    rec = json.loads(log[-1])
    assert rec["demoted_ids"] == [2]
    assert rec["demotion_reasons"] == {"2": "cooldown"}


def test_precheck_command_records_an_all_content_census(command_repo, monkeypatch, capsys):
    """#286 on the command path: a command hit is act-proof, so the census is
    all content and path_only is 0 by construction, not by luck."""
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(command_repo)})
    main(["hook", "precheck-command"])
    rec = json.loads((command_repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()[-1])
    assert rec["count"] == 1
    assert rec["matched"] == {"total": 1, "content": 1, "path_only": 0}


# --- hot path parses each scar file exactly once (#186) ---

def test_precheck_parses_each_scar_file_once(repo, monkeypatch, capsys):
    import scar.store as store_mod
    calls = []
    real = store_mod.parse_scar_text
    monkeypatch.setattr(store_mod, "parse_scar_text",
                        lambda text: (calls.append(1), real(text))[1])
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "x.py"),
                                      "new_string": "pass"}})
    assert main(["hook", "precheck"]) == 0
    assert len(calls) == 1, f"1 scar file parsed {len(calls)} times"


def test_firing_log_never_resolves_under_the_real_home_during_tests():
    """The guard on the guard (#228): if the autouse isolation fixture in
    conftest.py is ever removed or renamed, this fails instead of the suite
    silently writing into the developer's real firing log under their Scar
    state directory."""
    import pwd
    from pathlib import Path

    from scar.hooks import firing_log_path

    resolved = firing_log_path().resolve()
    # The account database, not $HOME: conftest repoints HOME per test.
    real_home = Path(pwd.getpwuid(__import__("os").getuid()).pw_dir).resolve()
    assert not resolved.is_relative_to(real_home), (
        f"firing log resolved inside the real home: {resolved} — the autouse "
        "isolation fixture in tests/conftest.py is not in effect")


def test_no_ambient_scar_variable_reaches_a_test():
    """#239: the suite must not inherit SCAR_* variables from the developer's
    shell. `SCAR_LOG_ZERO_HITS=1` — the flag the docs tell users to set to
    earn the retrieval denominator — turned
    test_precheck_logs_nothing_when_no_scars_fire red locally while CI stayed
    green, because CI does not set it. The developers most likely to hit that
    red are the ones who followed the instructions.

    conftest.py exports SCAR_AMBIENT_SENTINEL at session scope to stand in for
    such a shell variable. If it is visible here, the autouse fixture is no
    longer stripping ambient state and the suite's result depends on machine
    configuration again."""
    import os

    leaked = sorted(k for k in os.environ
                    if k.startswith("SCAR_") and k != "SCAR_STATE_DIR")
    assert leaked == [], (
        f"ambient SCAR_* variables reached a test: {leaked} — the autouse "
        "fixture in tests/conftest.py is not stripping them")


def test_precheck_logs_zero_hit_pass_when_opted_in(repo, monkeypatch, capsys, tmp_path):
    """The retrieval denominator (#217): without a record of edits the hook
    SAW and matched nothing, 'of edits touching anchored code, how often did
    injection occur' has no denominator. Opt-in because it is one log line per
    edit on the hot path."""
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    monkeypatch.setenv("SCAR_LOG_ZERO_HITS", "1")
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "unrelated" / "x.py"),
                                      "new_string": "pass"}})
    assert main(["hook", "precheck"]) == 0
    rec = json.loads((state / "firing-log.jsonl").read_text(encoding="utf-8").strip())
    assert rec["scar_ids"] == []
    assert rec["count"] == 0
    assert rec["repo"] == str(repo)


def test_precheck_zero_hit_logging_is_off_by_default(repo, monkeypatch, capsys, tmp_path):
    """Default must stay silent — one line per edit is real write volume and
    gc pressure, so nobody pays for it without asking."""
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    monkeypatch.delenv("SCAR_LOG_ZERO_HITS", raising=False)
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "unrelated" / "x.py"),
                                      "new_string": "pass"}})
    assert main(["hook", "precheck"]) == 0
    assert not (state / "firing-log.jsonl").exists()


def test_firing_record_carries_edit_id_when_payload_supplies_one(
        repo, monkeypatch, capsys, tmp_path):
    """Correlating a precheck with its posttool needs a shared key. ts is
    second-resolution, so it cannot order a same-second pair (#217)."""
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    feed(monkeypatch, {"tool_use_id": "toolu_abc123",
                       "tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0
    rec = json.loads((state / "firing-log.jsonl").read_text(encoding="utf-8").strip())
    assert rec["edit_id"] == "toolu_abc123"


def test_firing_record_omits_edit_id_when_payload_has_none(
        repo, monkeypatch, capsys, tmp_path):
    """Graceful degradation: whether a real harness supplies tool_use_id is
    not something this repo can verify, so its absence must be silent rather
    than a null key or a crash."""
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0
    rec = json.loads((state / "firing-log.jsonl").read_text(encoding="utf-8").strip())
    assert "edit_id" not in rec


# ---------------------------------------------------------------------------
# armed_ids: which fired scars could actually have been recorded as violated (#266)
# ---------------------------------------------------------------------------

def _scar_obj(id: int, violation: str = ""):
    from scar.model import Scar
    return Scar(id=id, type="deadend", title=f"S{id}", severity="medium",
                confidence=0.7, created="2026-08-29", authors=["t"],
                path_anchors=["src/"], violation=violation, status="active")


def test_log_firing_records_the_match_census_when_given(tmp_path, monkeypatch):
    """#286: `count` is min(matched, top_k). `matched` is what actually
    matched, split by signal, taken before the cut. Both live on the row so
    a reader can see the cap without guessing at it."""
    from scar.hooks import NO_CALL_SIGNALS, _log_firing
    from scar.match import MatchCensus
    from scar.store import ScarStore, init_scars

    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    init_scars(tmp_path)
    store = ScarStore.discover(tmp_path)

    _log_firing(store, "src/a.py", [_scar_obj(1)], signals=NO_CALL_SIGNALS,
                matched=MatchCensus(total=5, content=1, path_only=4))

    rec = json.loads((tmp_path / "state" / "firing-log.jsonl").read_text().strip())
    assert rec["count"] == 1
    assert rec["matched"] == {"total": 5, "content": 1, "path_only": 4}


def test_log_firing_omits_the_census_rather_than_zeroing_it(tmp_path, monkeypatch):
    """A writer that did not count must not write zeros: zeros claim the edit
    was observed and matched nothing. Absent means the writer did not say,
    the same convention as context_bytes. Every writer that exists today
    passes it; this guards the adapter that forgets."""
    from scar.hooks import NO_CALL_SIGNALS, _log_firing
    from scar.store import ScarStore, init_scars

    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    init_scars(tmp_path)
    store = ScarStore.discover(tmp_path)

    _log_firing(store, "src/a.py", [_scar_obj(1)], signals=NO_CALL_SIGNALS)

    rec = json.loads((tmp_path / "state" / "firing-log.jsonl").read_text().strip())
    assert "matched" not in rec


def test_log_firing_records_which_scars_were_armed(tmp_path, monkeypatch):
    """A scar with no `violation:` regex CANNOT be recorded as violated, so a
    compliance denominator that counts its firings pads the numerator with
    events incapable of failing.

    The hook already knows this at write time — it loaded the scar to inject
    it. Recording it removes the manual `git log -S'violation:'` reconstruction
    the published figure currently depends on.
    """
    from scar.hooks import NO_CALL_SIGNALS, _log_firing
    from scar.store import ScarStore, init_scars

    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    init_scars(tmp_path)
    store = ScarStore.discover(tmp_path)
    hits = [_scar_obj(1, violation="sleep\\(7\\)"), _scar_obj(2)]

    _log_firing(store, "src/a.py", hits, signals=NO_CALL_SIGNALS)

    rec = json.loads((tmp_path / "state" / "firing-log.jsonl").read_text().strip())
    assert rec["scar_ids"] == [1, 2]
    assert rec["armed_ids"] == [1]


def test_log_firing_records_empty_armed_ids_rather_than_omitting_them(
        tmp_path, monkeypatch):
    """`armed_ids: []` means 'none of these were armed'. A MISSING key means
    'this row predates the field'. Those are different facts and the second
    must never be inferred as the first — a scar armed last week was not armed
    last month, so back-filling would rewrite history in the flattering
    direction.
    """
    from scar.hooks import NO_CALL_SIGNALS, _log_firing
    from scar.store import ScarStore, init_scars

    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    init_scars(tmp_path)
    store = ScarStore.discover(tmp_path)

    _log_firing(store, "src/a.py", [_scar_obj(1)], signals=NO_CALL_SIGNALS)

    rec = json.loads((tmp_path / "state" / "firing-log.jsonl").read_text().strip())
    assert rec["armed_ids"] == []


# --- the cap is named in the injected header (#321) ---

def test_precheck_header_names_the_pre_cap_total_when_top_k_cut(repo, monkeypatch, capsys):
    """Five scars match payments/, top_k keeps three. The header must say so
    instead of rendering `3 match(es)` as if that were everything."""
    for i in range(2, 6):
        (repo / ".scars" / f"000{i}-x{i}.fence.md").write_text(
            SECOND_FENCE.replace("id: 2", f"id: {i}").replace("Retry needs backoff", f"S{i}"))
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "lower the sleep to 3"}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "3 of 5 matched shown" in ctx
    assert "3 match(es)" not in ctx


def test_precheck_header_is_unchanged_when_nothing_was_cut(repo, monkeypatch, capsys):
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "lower the sleep to 3"}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "(1 match(es))" in ctx
    assert "matched shown" not in ctx


def test_precheck_command_header_names_the_pre_cap_total_when_top_k_cut(
        command_repo, monkeypatch, capsys):
    for i in range(3, 7):
        (command_repo / ".scars" / f"000{i}-uv{i}.deadend.md").write_text(
            COMMAND_SCAR.replace("id: 2", f"id: {i}").replace(
                "Bare uv sync strips extras", f"Uv scar {i}"))
    feed(monkeypatch, {"tool_input": {"command": "uv sync"}, "cwd": str(command_repo)})
    assert main(["hook", "precheck-command"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "3 of 5 matched shown" in ctx


def test_session_notice_names_blocked(repo, monkeypatch, capsys):
    """#532: a scar held back by an unreadable field is named, with the files
    that cannot parse, so the knowledge it carried is not lost silently."""
    (repo / ".scars" / "0002-blocked.fence.md").write_text(
        FENCE.replace("id: 1", "id: 2").replace("severity: critical", "severity:"))
    feed(monkeypatch, {"cwd": str(repo)})
    assert main(["hook", "session-notice"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "1 active" in ctx
    assert "0002-blocked.fence.md" in ctx and "can never fire" in ctx


def test_precheck_does_not_inject_a_blocked_scar(repo, monkeypatch, capsys):
    (repo / ".scars" / "0001-vendor.fence.md").write_text(
        FENCE.replace("severity: critical", "severity:"))
    feed(monkeypatch, {"tool_input": {"file_path": str(repo / "payments" / "retry.py"),
                                      "new_string": "time.sleep(3)"}})
    assert main(["hook", "precheck"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep is 7s" not in ctx
    assert "0001-vendor.fence.md" in ctx and "NEVER fire" in ctx
