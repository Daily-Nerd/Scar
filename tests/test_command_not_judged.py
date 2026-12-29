"""#571: a reminder shown before a command cannot be judged.

Tripwires are checked after edits only, so such a firing never counts toward
`armed_firings`, `compliance.F` or the verdict figures, whatever the row says
about arming. It still counts as a firing."""
import io
import json

import pytest

from scar import firing_log, output
from scar.cli import main
from scar.store import init_scars

COMMAND_SCAR = r"""---
id: 1
type: deadend
title: Never push without the gate
severity: high
confidence: 0.9
created: 2026-09-02
authors: [mara]
anchors:
  - command: 'git push'
  - path: deploy/
violation: "force"
evidence:
  - issue: 571
status: active
---

Run the gate first.
"""

POINTER = "scar agent skill"
WHY = "violations: not measurable, shown only before commands, tripwires are checked on edits"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    init_scars(root)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(root)
    return root


def _fire(repo, ts, ids=(1,), armed=(1,), kind="command", **extra):
    """One precheck row as written before this change: a command row still
    says a verdict is expected."""
    row = {"ts": ts, "repo": str(repo),
           "target": "git push" if kind == "command" else "a.py",
           "scar_ids": list(ids), "count": len(ids), "edit_id": f"id-{ts}",
           "verdict_expected": bool(armed), **extra}
    if armed is not None:
        row["armed_ids"] = list(armed)
    if kind is not None:
        row["anchor_kind"] = kind
    return row


def _violate(repo, ts, ids=(1,), target="a.py", edit_id=None):
    row = {"ts": ts, "repo": str(repo), "target": target,
           "violation_ids": list(ids), "count": len(ids), "verdict_observed": True}
    if edit_id:
        row["edit_id"] = edit_id
    return row


def _write(tmp_path, rows):
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "firing-log.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _rows(tmp_path):
    log = tmp_path / "state" / "firing-log.jsonl"
    return [json.loads(x) for x in log.read_text().splitlines()]


def _json(capsys, *argv):
    capsys.readouterr()
    assert main([*argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _text(capsys, monkeypatch, tty, *argv):
    buf = None
    if tty:
        from rich.console import Console
        buf = io.StringIO()
        monkeypatch.setattr(output, "is_tty", lambda: True)
        monkeypatch.setattr(output, "console", Console(file=buf, width=400))
    capsys.readouterr()
    assert main(["stats", *argv]) == 0
    return buf.getvalue() if tty else capsys.readouterr().out


def _entry(block, sid=1):
    return {e["id"]: e for e in block["per_scar"]}[sid]


def _scopes(capsys, repo):
    """The same blocks from every scope that reports them."""
    default = _json(capsys, "stats")
    group, = _json(capsys, "stats", "--all-repos")["repos"]
    pooled = _json(capsys, "stats", "--repo", str(repo))
    return default, group, pooled


def _figures(compliance):
    return {k: compliance[k] for k in ("F", "V", "rate", "verdicts_expected",
                                       "verdicts_resolved", "verdict_completeness")}


NOTHING = {"F": 0, "V": 0, "rate": None, "verdicts_expected": 0,
           "verdicts_resolved": 0, "verdict_completeness": None}


@pytest.mark.parametrize("row, judged", [
    ({"anchor_kind": "command"}, False),
    ({"anchor_kind": "edit"}, True),
    ({}, True),
    ({"anchor_kind": None}, True),
    ({"anchor_kind": "Command"}, True),
    ({"anchor_kind": ["command"]}, True),
])
def test_only_the_exact_command_value_cannot_be_judged(row, judged):
    assert firing_log.can_be_judged(row) is judged


def test_command_only(repo, tmp_path, capsys):
    _write(tmp_path, [_fire(repo, "2026-08-01T09:00:00")])
    default, group, pooled = _scopes(capsys, repo)
    for block in (default, group):
        entry = _entry(block)
        assert (entry["count"], entry["command_count"], entry["armed_firings"],
                entry["armed_unknown"], entry["violations"]) == (1, 1, 0, 0, None)
        assert block["total_firings"] == 1 and block["command_firings"] == 1
        assert block["armed_firings"] == 0
        assert (block["verdicts_expected"], block["verdicts_unresolved"],
                block["verdicts_unplaceable"]) == (0, 0, 0)
        assert block["posttool_silent"] is False
    for block in (default, group, pooled):
        assert _figures(block["compliance"]) == NOTHING
        assert block["compliance"]["top_scar"]["id"] is None


@pytest.mark.parametrize("armed, expected", [(None, True), ([], False)],
                         ids=["no-armed-ids", "unarmed"])
def test_a_command_row_is_never_unknown_or_unplaceable(repo, tmp_path, capsys,
                                                       armed, expected):
    row = _fire(repo, "2026-08-01T09:00:00", armed=armed)
    row["verdict_expected"] = expected
    _write(tmp_path, [row])
    data = _json(capsys, "stats")
    assert (data["armed_unknown"], data["verdicts_unplaceable"]) == (0, 0)
    assert _entry(data)["violations"] is None


@pytest.mark.parametrize("kind", ["edit", None, "something-new"],
                         ids=["edit", "missing", "unrecognised"])
def test_every_other_kind_is_judged_as_before(repo, tmp_path, capsys, kind):
    _write(tmp_path, [_fire(repo, "2026-08-01T09:00:00", kind=kind),
                      _violate(repo, "2026-08-01T09:00:30",
                               edit_id="id-2026-08-01T09:00:00")])
    for block in _scopes(capsys, repo):
        assert _figures(block["compliance"]) == {
            "F": 1, "V": 1, "rate": 1.0, "verdicts_expected": 1,
            "verdicts_resolved": 1, "verdict_completeness": 1.0}


def test_mixed_firings_of_one_scar(repo, tmp_path, capsys):
    _write(tmp_path, [
        _fire(repo, "2026-08-01T09:00:00"),
        _fire(repo, "2026-08-02T09:00:00", kind="edit"),
        _violate(repo, "2026-08-02T09:00:30", edit_id="id-2026-08-02T09:00:00"),
        _fire(repo, "2026-08-03T09:00:00"),
    ])
    default, group, pooled = _scopes(capsys, repo)
    for block in (default, group):
        entry = _entry(block)
        assert (entry["count"], entry["command_count"], entry["armed_firings"],
                entry["violations"]) == (3, 2, 1, 1)
    for block in (default, group, pooled):
        assert _figures(block["compliance"]) == {
            "F": 1, "V": 1, "rate": 1.0, "verdicts_expected": 1,
            "verdicts_resolved": 1, "verdict_completeness": 1.0}


def test_a_violation_is_not_joined_to_a_command_firing(repo, tmp_path, capsys):
    """A command whose text is a file path still is not an armed firing."""
    _write(tmp_path, [_fire(repo, "2026-08-01T09:00:00", target="a.py"),
                      _violate(repo, "2026-08-01T09:00:30")])
    data = _json(capsys, "stats")
    assert (data["compliance"]["V"], data["compliance"]["violations_unmatched"]) == (0, 1)


def test_pooled_counts_across_repos(tmp_path, repo, capsys):
    _write(tmp_path, [_fire("/work/a", "2026-08-01T09:00:00"),
                      _fire("/work/b", "2026-08-02T09:00:00", kind="edit")])
    pooled = _json(capsys, "stats", "--repo", "/work/a", "--repo", "/work/b")
    assert pooled["total_firings"] == 2
    assert pooled["compliance"]["F"] == 1
    assert pooled["compliance"]["verdicts_expected"] == 1
    assert pooled["compliance"]["top_scar"]["repo"] == "/work/b"


@pytest.mark.parametrize("keep", [0, 1, 2])
def test_gc_changes_nothing(repo, tmp_path, capsys, monkeypatch, keep):
    _write(tmp_path, [
        _fire(repo, "2026-08-01T09:00:00"),
        _fire(repo, "2026-08-02T09:00:00", kind="edit"),
        _violate(repo, "2026-08-02T09:00:30", edit_id="id-2026-08-02T09:00:00"),
        _fire(repo, "2026-08-03T09:00:00", ids=[2], armed=[2],
              target="git push --token hunter2"),
    ])

    def snapshot():
        out = []
        for block in _scopes(capsys, repo):
            figures = block["compliance"]
            out.append((block.get("per_scar"), block.get("armed_firings"),
                        block.get("armed_unknown"), block["total_firings"],
                        {k: figures[k] for k in ("F", "V", "rate", "violations_unmatched",
                                                 "top_scar")}))
        return out

    before = snapshot()
    _json(capsys, "gc", "--max-firings", str(keep))
    assert snapshot() == before
    text = _text(capsys, monkeypatch, False)
    assert WHY in text
    assert "on violation-armed scar(s), command firings not counted" in text
    rollup = [r for r in _rows(tmp_path) if r.get("kind") == "rollup"]
    assert "hunter2" not in json.dumps(rollup)


@pytest.mark.parametrize("tty", [False, True], ids=["plain", "rich"])
@pytest.mark.parametrize("argv", [[], ["--all-repos"]], ids=["repo", "all-repos"])
def test_text_says_why_without_advising_a_tripwire(repo, tmp_path, capsys,
                                                   monkeypatch, tty, argv):
    _write(tmp_path, [_fire(repo, "2026-08-01T09:00:00"),
                      _fire(repo, "2026-08-02T09:00:00")])
    text = _text(capsys, monkeypatch, tty, *argv)
    assert WHY in text
    assert "no tripwire when fired" not in text
    assert POINTER not in text


@pytest.mark.parametrize("tty", [False, True], ids=["plain", "rich"])
def test_text_for_unarmed_edits_beside_commands(repo, tmp_path, capsys,
                                                monkeypatch, tty):
    _write(tmp_path, [_fire(repo, "2026-08-01T09:00:00"),
                      _fire(repo, "2026-08-02T09:00:00", kind="edit", armed=[])])
    text = _text(capsys, monkeypatch, tty)
    assert ("violations: not measurable, no tripwire when fired "
            "(1 more shown before commands)") in text
    assert text.count(POINTER) == 1


def _feed(monkeypatch, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


@pytest.mark.parametrize("argv, payload", [
    (["hook", "precheck-command"],
     {"tool_use_id": "c1", "tool_input": {"command": "git push"}}),
    (["hook", "codex-pretool"],
     {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "x1",
      "tool_input": {"command": "git push"}}),
    (["cascade-hook"],
     {"agent_action_name": "pre_run_command", "trajectory_id": "t1",
      "tool_info": {"command_line": "git push"}}),
], ids=["claude-code", "codex", "windsurf"])
def test_new_command_rows_expect_no_verdict(repo, tmp_path, monkeypatch, capsys,
                                            argv, payload):
    (repo / ".scars" / "0001-push.deadend.md").write_text(COMMAND_SCAR)
    payload = {"cwd": str(repo), **payload}
    payload.get("tool_info", {}).update(cwd=str(repo))
    _feed(monkeypatch, payload)
    main(argv)
    row, = _rows(tmp_path)
    assert row["anchor_kind"] == "command"
    assert row["armed_ids"] == [1]  # still records that the scar has a tripwire
    assert row["verdict_expected"] is False


def test_new_edit_rows_still_expect_a_verdict(repo, tmp_path, monkeypatch, capsys):
    (repo / ".scars" / "0001-push.deadend.md").write_text(COMMAND_SCAR)
    (repo / "deploy").mkdir()
    _feed(monkeypatch, {"tool_use_id": "e1", "cwd": str(repo),
                        "tool_input": {"file_path": str(repo / "deploy" / "a.sh"),
                                       "content": "echo hi\n"}})
    assert main(["hook", "precheck"]) == 0
    row, = _rows(tmp_path)
    assert (row["anchor_kind"], row["verdict_expected"]) == ("edit", True)
