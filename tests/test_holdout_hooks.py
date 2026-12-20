"""Opting into a study changes only eligible automatic reminders (#563)."""
import json

import pytest

import test_session_key
from scar import config, disposition, firing_log, hooks, mcp
from scar.cli import main
from test_holdout_config import experiment
from test_session_key import claude_command, claude_edit, feed

repo = test_session_key.repo

HELD, SHOWN = "example-2", "example-7"


def configure(repo, **changes):
    plan = experiment(**changes)
    (repo / ".scars/config.json").write_text(json.dumps({"experiments": {"holdout": [plan]}}))
    return plan


def precheck(monkeypatch, capsys, payload, kind="precheck"):
    feed(monkeypatch, payload)
    assert main(["hook", kind]) == 0
    out, err = capsys.readouterr()
    assert not err and not hooks.hook_failures_path().exists()
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


def rows():
    return firing_log.read_firing_log_records(hooks.firing_log_path())


def test_edit_with_no_match_never_reads_config(repo, monkeypatch, capsys):
    configure(repo)
    monkeypatch.setattr(config, "load", lambda _: pytest.fail("loaded before a match"))
    edit = claude_edit(repo, session_id=HELD)
    edit["tool_input"] = {"file_path": str(repo / "docs.md"), "new_string": "unrelated"}
    assert not precheck(monkeypatch, capsys, edit)
    assert rows() == []


@pytest.mark.parametrize("enabled", [False, True])
def test_a_rule_without_an_id_cannot_discard_origin_for_the_other_rule(
        repo, monkeypatch, capsys, enabled):
    configure(repo, enabled=enabled)
    text = test_session_key.FENCE.replace("id: 1\n", "")
    (repo / ".scars/0003-no-id.fence.md").write_text(text)
    payload = claude_edit(repo, session_id=HELD, tool_name="Edit")
    payload["tool_input"].update(old_string="time.sleep(7)", new_string="time.sleep(3)")
    assert "vendor window" in precheck(monkeypatch, capsys, payload)
    (row,) = rows()
    assert None in row["armed_ids"]
    assert row["violation_origin"] == {"1": "introduced"}


@pytest.mark.parametrize("severity", ["low", "critical"])
def test_an_unarmed_copy_cannot_erase_the_armed_match_with_the_same_id(
        repo, monkeypatch, capsys, severity):
    configure(repo)
    copy = "\n".join(line for line in test_session_key.FENCE.splitlines()
                     if not line.startswith("violation:"))
    (repo / ".scars/0001-copy.fence.md").write_text(copy.replace("critical", severity))
    payload = claude_edit(repo, session_id=HELD, tool_name="Edit")
    payload["tool_input"].update(old_string="time.sleep(7)", new_string="time.sleep(3)")
    assert not precheck(monkeypatch, capsys, payload)
    (row,) = rows()
    assert row["matched"]["total"] == 2
    assert row["holdout"]["1"]["armed"] is True
    assert row["violation_origin"] == {"1": "introduced"}


@pytest.mark.parametrize("invalid", [{"share": 2}, {"prereg_sha256": ""}, {"assign": "v2"}])
def test_bad_opt_in_leaves_reminder_on_and_reports_an_error(repo, monkeypatch, capsys, invalid):
    configure(repo, **invalid)
    assert "Do not lower" in precheck(monkeypatch, capsys, claude_edit(repo, session_id=HELD))
    assert rows()[0]["holdout"] == {}
    assert main(["lint", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert any("experiments.holdout" in f["message"] and f["level"] == "error" for f in findings)


@pytest.mark.parametrize("bad", ["{", '{"signed_from": "x"}'])
def test_unusable_config_never_swallows_a_reminder(repo, monkeypatch, capsys, bad):
    (repo / ".scars/config.json").write_text(bad)
    assert "Do not lower" in precheck(monkeypatch, capsys, claude_edit(repo, session_id=HELD))
    assert rows()[0]["holdout"] == {}


@pytest.mark.parametrize("session,arm", [(HELD, "held_out"), (SHOWN, "treated"),
                                         (None, "unassigned")])
@pytest.mark.parametrize("path_only", [True, False])
def test_edit_group_and_visibility_replay_from_the_row(repo, monkeypatch, capsys,
                                                       session, arm, path_only):
    plan = configure(repo)
    edit = claude_edit(repo, session_id=session)
    if path_only:
        edit["tool_input"]["new_string"] = "x = 2"
    text = precheck(monkeypatch, capsys, edit)
    (row,) = rows()
    assert row["holdout"] == {"1": {
        "experiment": plan["id"], "arm": arm, "share": plan["share"], "assign": "v1",
        "prereg_sha256": plan["prereg_sha256"], "armed": True,
    }}
    if session:
        assert session not in json.dumps(row)
        entry = row["holdout"]["1"]
        assert disposition.assign_arm(entry["experiment"], row["session_key"], 1, entry["share"]) == arm
    else:
        assert "session_key" not in row and "session_key" in row["absent_keys"]
    if arm == "held_out":
        assert not text
        assert row["count"] == 0 and row["matched"]["total"] == 1
        assert row["scar_ids"] == row["armed_ids"] == row["demoted_ids"] == []
        assert row["demotion_reasons"] == {} and "matched_by" not in row
        assert row["verdict_expected"] is False
    else:
        assert ("path-only match" if path_only else "Do not lower") in text
        assert row["scar_ids"] == row["armed_ids"] == [1] and row["verdict_expected"]
        assert row["demoted_ids"] == ([1] if path_only else [])


def test_enabled_toggle_and_cooldown_do_not_turn_a_hidden_match_into_a_showing(
        repo, monkeypatch, capsys):
    for i, (enabled, session) in enumerate([(True, HELD), (True, SHOWN), (True, HELD),
                                            (False, HELD), (True, HELD)]):
        configure(repo, enabled=enabled)
        edit = claude_edit(repo, session_id=session, tool_use_id=f"call-{i}")
        text = precheck(monkeypatch, capsys, edit)
        if i == 1:
            assert "Do not lower" in text and "already shown" not in text
        elif i == 3:
            assert "already shown" in text and not rows()[-1]["holdout"]
        else:
            assert not text
    assert [r["scar_ids"] for r in rows()] == [[], [1], [], [1], []]


def test_bash_suppresses_full_and_cooled_matches_and_records_unarmed(
        repo, monkeypatch, capsys):
    configure(repo)
    results = [precheck(monkeypatch, capsys, claude_command(
        repo, session_id=session, tool_use_id=f"call-{i}"), "precheck-command")
        for i, session in enumerate((HELD, SHOWN, HELD, SHOWN))]
    assert not results[0] and not results[2]
    assert "Always run" in results[1] and "already shown" in results[3]
    assert [r["demoted_ids"] for r in rows()] == [[], [], [], [2]]
    assert [r["holdout"]["2"]["arm"] for r in rows()] == ["held_out", "treated"] * 2
    for row in rows():
        assert row["holdout"]["2"]["armed"] is False
        assert "uv sync" not in json.dumps(row["holdout"])


def test_manual_lookups_after_withholding_still_render_without_writing(
        repo, monkeypatch, capsys):
    configure(repo)
    assert not precheck(monkeypatch, capsys, claude_edit(repo, session_id=HELD))
    before = rows()
    assert len(before) == 1
    path = "payments/retry.py"
    for args in (["inject", "--path", path], ["why", path]):
        assert main(args) == 0
        assert "vendor window" in capsys.readouterr().out
    for method in ("scar_query", "scar_why"):
        result = mcp._handle("tools/call", {"name": method,
                            "arguments": {"repo": str(repo), "path": path}})
        assert "vendor window" in result["content"][0]["text"]
    assert rows() == before
