"""Holdout through the Codex and Windsurf hook entry points."""

import json

import pytest

from scar import cascade
from scar.cli import main

import test_codex
from test_cascade import command_payload, log_rows, write_payload
from test_session_key import codex_bash, expected_key, feed

repo = test_codex.repo

# Known v1 assignments for the experiment below. Codex withholds 1 and
# treats 3. Windsurf withholds 1 and 2 and treats 3.
CODEX = "private-session-5"
WINDSURF = "private-session-1"
PLAN = {"id": "adapter", "share": 0.5, "assign": "v1", "prereg_sha256": "a" * 64}


def configure(repo, ids, *, enabled=True):
    experiment = {**PLAN, "scars": ids, "enabled": enabled}
    (repo / ".scars" / "config.json").write_text(
        json.dumps({"experiments": {"holdout": [experiment]}}))


def entry(arm, armed=True):
    return {"experiment": PLAN["id"], "share": PLAN["share"], "assign": PLAN["assign"],
            "prereg_sha256": PLAN["prereg_sha256"], "arm": arm, "armed": armed}


def assert_hidden(row, sid, *, armed=True):
    assert row["holdout"] == {str(sid): entry("held_out", armed)}
    assert row["scar_ids"] == row["armed_ids"] == row["demoted_ids"] == []
    assert row["count"] == 0 and row["verdict_expected"] is False
    assert row["demotion_reasons"] == {} and "matched_by" not in row
    assert row["matched"]["total"] == 1


def add_rule(repo, sid, directory="payments/"):
    text = (test_codex.FENCE.replace("id: 1", f"id: {sid}").replace("payments/", directory)
            .replace("Sleep is 7s for vendor window", f"Other rule {sid}"))
    (repo / ".scars" / f"{sid:04d}-other.fence.md").write_text(text)


def codex_add(repo, written, *, session=CODEX, call="call-1"):
    patch = f"*** Begin Patch\n*** Add File: payments/a.py\n+{written}\n*** End Patch"
    return {**test_codex.codex_patch(repo, patch, tool_use_id=call), "session_id": session}


@pytest.mark.parametrize("written", ["time.sleep(3)", "lower the sleep to 3"])
def test_codex_hides_hint_or_body_even_on_replay(repo, monkeypatch, capsys, written):
    configure(repo, [1])
    for call in ("call-1", "call-1", "call-2"):
        feed(monkeypatch, codex_add(repo, written, call=call))
        assert main(["hook", "codex-pretool"]) == 0
        assert capsys.readouterr() == ("", "")
    rows = log_rows(repo)
    assert [row["edit_id"] for row in rows] == ["call-1", "call-1", "call-2"]
    for row in rows:
        assert_hidden(row, 1)
        assert row["session_key"] == expected_key("codex", CODEX)
        assert row["violation_origin"] == ({"1": "introduced"} if "sleep(3)" in written else {})


def test_serial_codex_deliveries_keep_assignment_when_the_second_cools(repo, monkeypatch, capsys):
    configure(repo, [1])
    payload = codex_add(repo, "lower the sleep", session="private-session-0")
    for _ in range(2):
        feed(monkeypatch, payload)
        assert main(["hook", "codex-pretool"]) == 0
        assert "Sleep is" in capsys.readouterr().out
    first, second = log_rows(repo)
    assert first["edit_id"] == second["edit_id"]
    assert first["demoted_ids"] == [] and second["demotion_reasons"] == {"1": "cooldown"}
    assert first["holdout"] == second["holdout"] == {"1": entry("treated")}


def test_codex_projects_each_target_after_assignment(repo, monkeypatch, capsys):
    add_rule(repo, 3, "brand/")
    configure(repo, [1, 3])
    patch = """*** Begin Patch
*** Add File: payments/a.py
+time.sleep(3)
*** Add File: brand/b.py
+x = 1
*** End Patch"""
    feed(monkeypatch, {**test_codex.codex_patch(repo, patch), "session_id": CODEX})
    assert main(["hook", "codex-pretool"]) == 0
    context = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Other rule 3" in context and "path-only match" in context
    assert "Sleep is" not in context and "of 2" not in context
    rows = log_rows(repo)
    assert len(rows) == 2
    by_file = {r["target"]: r for r in rows}
    hidden = by_file[str(repo / "payments/a.py")]
    assert_hidden(hidden, 1)
    assert hidden["violation_origin"] == {"1": "introduced"}
    visible = by_file[str(repo / "brand/b.py")]
    assert visible["scar_ids"] == visible["demoted_ids"] == visible["armed_ids"] == [3]
    assert visible["matched_by"] == {"3": ["path"]}
    assert visible["holdout"] == {"3": entry("treated")}
    assert visible["violation_origin"] == {}


def test_codex_bash_uses_the_codex_session(repo, monkeypatch, capsys):
    configure(repo, [2])
    session = "private-session-0"  # v1 withholds 2 for Codex
    feed(monkeypatch, codex_bash(repo, session_id=session))
    assert main(["hook", "codex-pretool"]) == 0
    assert capsys.readouterr() == ("", "")
    [row] = log_rows(repo)
    assert_hidden(row, 2, armed=False)
    assert row["session_key"] == expected_key("codex", session)


def test_codex_bash_cooldown_changes_the_hint_but_keeps_the_arm(repo, monkeypatch, capsys):
    configure(repo, [2])
    payload = codex_bash(repo, session_id=CODEX)
    for hint in ("Always run uv sync --all-extras.", "already shown in the last 4h"):
        feed(monkeypatch, payload)
        assert main(["hook", "codex-pretool"]) == 0
        assert hint in capsys.readouterr().out
    first, second = log_rows(repo)
    assert first["edit_id"] == second["edit_id"]
    assert first["demoted_ids"] == [] and second["demotion_reasons"] == {"2": "cooldown"}
    assert first["holdout"] == second["holdout"] == {"2": entry("treated", armed=False)}

    # Even the one-line reminder must disappear for a withheld session.
    feed(monkeypatch, codex_bash(repo, session_id="private-session-0", tool_use_id="other"))
    assert main(["hook", "codex-pretool"]) == 0
    assert capsys.readouterr() == ("", "")
    assert_hidden(log_rows(repo)[-1], 2, armed=False)


@pytest.mark.parametrize("host", ["codex", "windsurf"])
def test_no_backfill_after_the_three_match_cut(repo, monkeypatch, capsys, host):
    for sid in (3, 4, 5):
        add_rule(repo, sid)
    configure(repo, [1])
    if host == "codex":
        feed(monkeypatch, codex_add(repo, "lower the sleep"))
        assert main(["hook", "codex-pretool"]) == 0
        text = capsys.readouterr().out
    else:
        feed(monkeypatch, write_payload(repo, "lower the sleep", WINDSURF))
        assert main(["cascade-hook"]) == cascade.BLOCK_EXIT
        text = capsys.readouterr().err
    assert "2 of 3 matched shown" in text and "Sleep is" not in text
    [row] = log_rows(repo)
    assert row["scar_ids"] == row["armed_ids"] == [3, 4]
    assert set(row["matched_by"]) == {"3", "4"}
    assert row["matched"]["total"] == 4
    assert row["holdout"] == {"1": entry("held_out")}


@pytest.mark.parametrize("host", ["codex", "windsurf"])
def test_withheld_edit_still_gets_its_warning_and_verdict(repo, monkeypatch, capsys, host):
    configure(repo, [1])
    if host == "codex":
        pre = codex_add(repo, "time.sleep(3)")
        post = {**pre, "hook_event_name": "PostToolUse", "tool_response": {"success": True}}
        before, after = ["hook", "codex-pretool"], ["hook", "codex-posttool"]
    else:
        pre = write_payload(repo, "# lower the sleep\ntime.sleep(3)", WINDSURF)
        post = {**pre, "agent_action_name": "post_write_code"}
        before = after = ["cascade-hook"]
    feed(monkeypatch, pre)
    assert main(before) == 0
    assert capsys.readouterr() == ("", "")
    feed(monkeypatch, post)
    assert main(after) == 0
    assert "Sleep is" in capsys.readouterr().out
    hidden, verdict = log_rows(repo)
    assert_hidden(hidden, 1)
    assert verdict["violation_ids"] == [1] and "holdout" not in verdict
    assert verdict["target"] == hidden["target"]
    assert verdict["session_key"] == hidden["session_key"]


@pytest.mark.parametrize("sid", [1, 2], ids=["edit", "command"])
def test_windsurf_silent_retry_does_not_consume_real_block(repo, monkeypatch, capsys, sid):
    configure(repo, [sid])
    payload = (write_payload(repo, "# lower the sleep\ntime.sleep(3)", WINDSURF)
               if sid == 1 else command_payload(repo, "uv sync", WINDSURF))
    for _ in range(2):
        feed(monkeypatch, payload)
        assert main(["cascade-hook"]) == 0
        assert capsys.readouterr() == ("", "")
    [row] = log_rows(repo)
    assert_hidden(row, sid, armed=sid == 1)
    assert row["block_capable"] is False
    assert row["violation_origin"] == ({"1": "unknown"} if sid == 1 else {})
    assert row["absent_keys"] == ["edit_id", "context_bytes"]
    key = expected_key("windsurf", WINDSURF)
    assert row["session_key"] == key
    assert set(cascade._load_fire_state()) == {f"s1:h|{key}|{sid}|{row['target']}"}

    configure(repo, [sid], enabled=False)
    feed(monkeypatch, payload)
    assert main(["cascade-hook"]) == cascade.BLOCK_EXIT
    assert f"#{sid}" in capsys.readouterr().err
    feed(monkeypatch, payload)
    assert main(["cascade-hook"]) == 0
    assert capsys.readouterr().err == ""
    assert [r["scar_ids"] for r in log_rows(repo)] == [[], [sid]]


def test_windsurf_mixed_block_and_holdout_share_one_row(repo, monkeypatch, capsys):
    add_rule(repo, 3)
    configure(repo, [1, 3])
    payload = write_payload(repo, "lower the sleep", WINDSURF)
    feed(monkeypatch, payload)
    assert main(["cascade-hook"]) == cascade.BLOCK_EXIT
    out, err = capsys.readouterr()
    assert out == "" and "Other rule 3" in err and "Sleep is" not in err and "of 2" not in err
    feed(monkeypatch, payload)
    assert main(["cascade-hook"]) == 0
    out, err = capsys.readouterr()
    assert err == "" and "Other rule 3" in out and "Sleep is" not in out
    [row] = log_rows(repo)
    assert row["scar_ids"] == row["armed_ids"] == [3]
    assert row["block_capable"] is True
    assert set(row["matched_by"]) == {"3"}
    assert row["holdout"] == {"1": entry("held_out"), "3": entry("treated")}


def test_missing_trajectory_keeps_the_block_unassigned(repo, monkeypatch, capsys):
    configure(repo, [1])
    payload = write_payload(repo, "lower the sleep")
    del payload["trajectory_id"]
    feed(monkeypatch, payload)
    assert main(["cascade-hook"]) == cascade.BLOCK_EXIT
    assert "Sleep is" in capsys.readouterr().err
    [row] = log_rows(repo)
    assert row["scar_ids"] == [1] and "session_key" in row["absent_keys"]
    assert row["holdout"] == {"1": entry("unassigned")}


def test_windsurf_surface_only_has_no_arm_or_fire_key(repo, monkeypatch, capsys):
    configure(repo, [1])
    feed(monkeypatch, write_payload(repo, "x = 2", WINDSURF))
    assert main(["cascade-hook"]) == 0
    assert "Sleep is" in capsys.readouterr().out
    assert log_rows(repo) == [] and not cascade.fire_state_path().exists()


def test_windsurf_cannot_remember_mixed_block(repo, monkeypatch, capsys):
    add_rule(repo, 3)
    configure(repo, [1, 3])
    monkeypatch.setattr(cascade, "_remember_fired", lambda keys: False)
    feed(monkeypatch, write_payload(repo, "lower the sleep", WINDSURF))
    assert main(["cascade-hook"]) == 0
    out, err = capsys.readouterr()
    assert err == "" and "Other rule 3" in out and "Sleep is" not in out
    assert log_rows(repo) == []
