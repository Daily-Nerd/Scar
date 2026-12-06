"""Hook payloads are validated once, where they enter (#514).

A payload comes from another program. Its outer shape was checked, its field
types were assumed, so a list where a string belongs failed deep inside a
handler (`EVENTS.get([...])` raised `unhashable type: 'list'`) and the
fail-open net recorded it as an internal failure. A payload with a wrong-typed
field is now "not an event we act on": exit 0, no internal failure, and a
separate malformed-payload record so the evidence is not lost.
"""
import io
import json
import subprocess

import pytest

from scar import hooks
from scar.cli import main
from scar.store import init_scars

WRONG = [["x"], {"a": 1}, 7, True, 1.5]


def _stdin(monkeypatch, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


def _rows(path):
    return ([json.loads(x) for x in path.read_text().splitlines()]
            if path.exists() else [])


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    return tmp_path


def _run(monkeypatch, argv, payload):
    _stdin(monkeypatch, payload)
    return main(argv)


def _assert_rejected(monkeypatch, argv, payload, capsys):
    capsys.readouterr()
    assert _run(monkeypatch, argv, payload) == 0
    out = capsys.readouterr().out
    assert out.strip() == ""
    assert _rows(hooks.hook_failures_path()) == []
    assert _rows(hooks.malformed_payloads_path()), "evidence must be kept"


CASCADE = ["cascade-hook"]
CASES = [
    ("cascade action", CASCADE,
     lambda v: {"agent_action_name": v}),
    ("cascade tool_info", CASCADE,
     lambda v: {"agent_action_name": "pre_write_code", "tool_info": v}),
    ("cascade file_path", CASCADE,
     lambda v: {"agent_action_name": "pre_write_code",
                "tool_info": {"file_path": v}}),
    ("cascade command_line", CASCADE,
     lambda v: {"agent_action_name": "pre_run_command",
                "tool_info": {"command_line": v}}),
    ("cascade cwd", CASCADE,
     lambda v: {"agent_action_name": "pre_run_command",
                "tool_info": {"command_line": "ls", "cwd": v}}),
    ("claude precheck file_path", ["hook", "precheck"],
     lambda v: {"tool_input": {"file_path": v}}),
    ("claude precheck tool_input", ["hook", "precheck"],
     lambda v: {"tool_input": v}),
    ("claude posttool notebook_path", ["hook", "posttool"],
     lambda v: {"tool_input": {"notebook_path": v}}),
    ("claude command", ["hook", "precheck-command"],
     lambda v: {"tool_input": {"command": v}}),
    ("claude command cwd", ["hook", "precheck-command"],
     lambda v: {"cwd": v, "tool_input": {"command": "ls"}}),
    ("claude session cwd", ["hook", "session-notice"],
     lambda v: {"cwd": v}),
    ("claude stop session_id", ["hook", "stop-drafter"],
     lambda v: {"session_id": v, "cwd": "."}),
    ("claude stop transcript", ["hook", "stop-drafter"],
     lambda v: {"session_id": "s", "transcript_path": v}),
    ("codex command", ["hook", "codex-pretool"],
     lambda v: {"tool_name": "apply_patch", "tool_input": {"command": v}}),
    ("codex post cwd", ["hook", "codex-posttool"],
     lambda v: {"tool_name": "apply_patch", "cwd": v,
                "tool_input": {"command": "x"}}),
    ("codex session cwd", ["hook", "codex-session-notice"],
     lambda v: {"cwd": v}),
]


@pytest.mark.parametrize("label,argv,build", CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("bad", WRONG, ids=lambda v: type(v).__name__)
def test_wrong_typed_field_is_rejected_at_the_boundary(
        repo, monkeypatch, capsys, label, argv, build, bad):
    if label.endswith(("tool_input", "tool_info")) and isinstance(bad, dict):
        pytest.skip("a dict is the right type for the container")
    if label.endswith(" command") and bad == ["x"]:
        pytest.skip("a list of text is a valid argv")
    _assert_rejected(monkeypatch, argv, build(bad), capsys)


@pytest.mark.parametrize("argv", [CASCADE, ["hook", "precheck"],
                                  ["hook", "session-notice"],
                                  ["hook", "codex-pretool"]])
@pytest.mark.parametrize("raw", [[], 7, "s"])
def test_non_object_payload_is_rejected_not_crashed(
        repo, monkeypatch, capsys, argv, raw):
    _assert_rejected(monkeypatch, argv, raw, capsys)


def test_malformed_record_names_hook_field_and_type(repo, monkeypatch):
    _run(monkeypatch, CASCADE, {"agent_action_name": ["pre_write_code"]})
    (row,) = _rows(hooks.malformed_payloads_path())
    assert row["hook"] == "cascade-hook"
    assert row["field"] == "agent_action_name"
    assert row["got"] == "list"
    assert "ts" in row


def test_doctor_reports_malformed_payloads_apart_from_failures(
        repo, monkeypatch):
    from scar.agent import doctor
    _run(monkeypatch, CASCADE, {"agent_action_name": ["x"]})
    findings = doctor(repo)
    assert any("malformed payload" in f and "cascade-hook" in f
               for f in findings)
    assert not any("internal failure" in f for f in findings)


def test_well_formed_payloads_are_unchanged(repo, monkeypatch):
    f = repo / "a.py"
    f.write_text("x = 1\n")
    assert _run(monkeypatch, CASCADE,
                {"agent_action_name": "pre_write_code",
                 "tool_info": {"file_path": str(f)}}) == 0
    assert _run(monkeypatch, ["hook", "precheck"],
                {"tool_input": {"file_path": str(f), "content": "x"}}) == 0
    # absent and null optional fields are fine
    assert _run(monkeypatch, ["hook", "precheck"],
                {"tool_input": None, "cwd": None}) == 0
    assert _run(monkeypatch, CASCADE, {"agent_action_name": "other"}) == 0
    assert _rows(hooks.malformed_payloads_path()) == []
    assert _rows(hooks.hook_failures_path()) == []


# ---------------------------------------------------------------------------
# The two logs share one guarded reader/appender
# ---------------------------------------------------------------------------

def test_doctor_survives_a_non_utf8_malformed_log(repo):
    from scar.agent import doctor
    path = hooks.malformed_payloads_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    good = json.dumps({"ts": "2026-01-01T00:00:00", "hook": "precheck",
                       "field": "cwd", "got": "list"})
    path.write_bytes(b"\xff\xfe junk\n" + good.encode() + b"\n")
    findings = doctor(repo)
    assert any("precheck" in f and "malformed payload" in f for f in findings)


def test_failure_log_reader_survives_non_utf8_too(repo):
    path = hooks.hook_failures_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe junk\n")
    assert hooks.hook_failure_summary() == []


def test_recording_over_the_cap_survives_a_non_utf8_log(repo, monkeypatch):
    path = hooks.malformed_payloads_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\n" * (hooks.HOOK_FAILURE_LOG_MAX_BYTES // 2 + 10))
    _stdin(monkeypatch, {"cwd": ["x"]})
    assert main(["hook", "session-notice"]) == 0
    assert _rows(hooks.hook_failures_path()) == []


# ---------------------------------------------------------------------------
# Reject only what the hook acts on
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [["hook", "precheck"], ["hook", "posttool"]])
@pytest.mark.parametrize("field", ["transcript_path", "session_id"])
def test_wrong_typed_telemetry_field_does_not_drop_the_event(
        repo, monkeypatch, argv, field):
    (repo / "a.py").write_text("x = 1\n")
    seen = []
    monkeypatch.setattr(hooks.ScarStore, "discover",
                        staticmethod(lambda p: seen.append(p) or None))
    payload = {"tool_input": {"file_path": str(repo / "a.py")},
               field: ["not", "a", "string"]}
    assert _run(monkeypatch, argv, payload) == 0
    assert seen, "handler must still run past the boundary"
    (row,) = _rows(hooks.malformed_payloads_path())
    assert row["field"] == field and row["got"] == "list"
    assert _rows(hooks.hook_failures_path()) == []


def test_codex_argv_command_still_matches_command_anchors(repo, monkeypatch):
    from scar import codex
    got = []

    def spy(payload, runtime="x"):
        got.append(payload["tool_input"]["command"])
        return 0
    monkeypatch.setattr(codex, "_precheck_command_payload", spy)
    payload = {"tool_name": "Bash",
               "tool_input": {"command": ["bash", "-lc", "rm -rf build"]}}
    assert _run(monkeypatch, ["hook", "codex-pretool"], payload) == 0
    assert got == ["bash -lc rm -rf build"]
    assert _rows(hooks.malformed_payloads_path()) == []


@pytest.mark.parametrize("bad", [["bash", 1], [["a"]], {"a": 1}, 7])
def test_codex_command_that_is_not_text_or_argv_is_malformed(
        repo, monkeypatch, capsys, bad):
    _assert_rejected(monkeypatch, ["hook", "codex-pretool"],
                     {"tool_name": "Bash", "tool_input": {"command": bad}},
                     capsys)
