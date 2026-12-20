"""An experimental exposure is neither a showing nor a failed match (#563)."""

import hashlib
import io
import json
from pathlib import Path

import pytest

from scar import cli, firing_log, hooks
from test_codex import FENCE

PLAN = b"Prespecified checks\r\n"
PIN = hashlib.sha256(PLAN).hexdigest()
A, B = "a" * 64, "b" * 64


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = (tmp_path / "a").resolve()
    (root / ".scars").mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path))
    return str(root)


def _stats(capsys, rows, *args, code=0):
    if rows is not None:
        hooks.firing_log_path().write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert cli.main(["stats", "--json", *args]) == code
    return json.loads(capsys.readouterr().out)


def _pre(repo, arm="held_out", *, sid=7, experiment="trial", pin=PIN, armed=True,
         session=A, call="edit", **changes):
    shown = [] if arm == "held_out" else [sid]
    entry = {"experiment": experiment, "assign": "v1", "share": 0.5,
             "arm": arm, "armed": armed, "prereg_sha256": pin}
    row = {"repo": repo, "runtime": "codex", "ts": "2026-08-30T09:00:00",
           "target": "a.py", "anchor_kind": "edit", "scar_ids": shown,
           "armed_ids": shown if armed else [], "verdict_expected": bool(shown and armed),
           "holdout": {str(sid): entry}, "violation_origin": {str(sid): "introduced"}}
    if session:
        row["session_key"] = session
    if call:
        row["edit_id"] = call
    return {**row, **changes}


def _post(pre, **changes):
    identity = {k: pre[k] for k in ("repo", "runtime", "target", "edit_id", "session_key")
                if k in pre}
    return {**identity, "ts": "2026-08-30T09:00:01", "verdict_observed": True,
            "violation_ids": [7], "violation_origin_version": 1, **changes}


def _only(data):
    assert data["holdout"]["active"] is True
    (entry,) = data["holdout"]["per_scar"]
    return entry


def test_legacy_and_disabled_logs_have_no_active_experiment_or_metric_changes(repo, capsys):
    old = _pre(repo, "treated")
    old.pop("holdout")
    legacy = _stats(capsys, [old, _post(old)])
    disabled = _stats(capsys, [{**old, "holdout": {}}, _post(old)])
    assert legacy["holdout"] == {"active": False, "per_scar": []}
    assert legacy == disabled
    assert "holdout_active" not in legacy["compliance"]


def test_isolated_hidden_edit_preserves_its_origin_but_contributes_no_showing(repo, capsys):
    pre = _pre(repo)
    clean = _stats(capsys, [pre, _post(pre, violation_ids=[])])
    data = _stats(capsys, [pre, _post(pre)])
    assert _only(data) == {
        "repo": repo, "id": 7, "experiment": "trial", "assign": "v1", "share": 0.5,
        "prereg_sha256": [PIN], "prereg_ok": None,
        "arms": {"treated": {"F": 0, "V": 0}, "held_out": {"F": 1, "V": 1}},
        "unassigned": {"F": 0, "V": 0}, "arm_unknown": 0,
    }
    assert data["compliance"]["F"] == data["compliance"]["V"] == data["total_firings"] == 0
    assert data["compliance"]["violations_unmatched"] == data["retrieval_misses"] == 1
    assert clean["compliance"]["violations_unmatched"] == clean["retrieval_misses"] == 0
    assert data["compliance"] == {**clean["compliance"], "violations_unmatched": 1}
    assert data["violation_origin"]["per_scar"][0]["introduced"] == 1
    assert data["injection_rate"] is None
    limits = data["holdout"]["limits"].lower()
    for phrase in ("small", "sessions", "violation rates", "checking", "no large effect",
                   "full-body", "manual", "windsurf", "not measurable"):
        assert phrase in limits
    assert "no effect" not in limits
    assert not any(c.isdigit() for c in limits)


def test_hidden_claude_edit_still_gets_its_warning_and_origin(repo, monkeypatch, capsys):
    scars = Path(repo) / ".scars"
    (scars / "0007-retry.fence.md").write_text(FENCE.replace("id: 1", "id: 7"))
    trial = {"id": "trial", "assign": "v1", "scars": [7], "enabled": True,
             "share": 0.5, "prereg_sha256": PIN}
    (scars / "config.json").write_text(json.dumps({"experiments": {"holdout": [trial]}}))
    # Fixed v1 assignment in the held-out arm.
    payload = {"tool_name": "Edit", "tool_use_id": "e", "session_id": "study-2",
               "tool_input": {"file_path": str(Path(repo) / "payments/retry.py"),
                              "old_string": "time.sleep(7)", "new_string": "time.sleep(3)"}}
    for event in ("precheck", "posttool"):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert cli.main(["hook", event]) == 0
        out = capsys.readouterr().out
        if event == "precheck":
            assert not out
        else:
            assert "Sleep is 7s" in out
    before, after = firing_log.read_firing_log_records(hooks.firing_log_path())
    assert before["edit_id"] == after["edit_id"] == "e"
    assert before["scar_ids"] == before["armed_ids"] == []
    assert before["holdout"]["7"]["prereg_sha256"] == PIN
    data = _stats(capsys, None)
    assert _only(data)["arms"]["held_out"] == {"F": 1, "V": 1}
    assert data["violation_origin"]["per_scar"][0]["introduced"] == 1
    assert data["compliance"]["F"] == data["compliance"]["V"] == 0


def test_held_out_only_is_neither_a_shown_edit_nor_proof_of_zero_hit_logging(repo, capsys):
    seen = _pre(repo, "treated", call="shown", session=B)
    hidden = _pre(repo)
    zero = _pre(repo, call="miss", holdout={})
    assert _stats(capsys, [seen, hidden])["injection_rate"] is None
    data = _stats(capsys, [seen, hidden, zero])
    assert data["edits_observed"] == 3
    assert data["injection_rate"] == 0.333


def test_hidden_command_is_an_exposure_without_a_command_reminder(repo, capsys):
    one = _pre(repo, anchor_kind="command")
    two = _pre(repo, "treated", anchor_kind="command", session=B, call="next")
    hidden = _stats(capsys, [one, _post(one)])
    assert hidden["instrument_disconnected"] is False
    assert hidden["total_firings"] == 0
    data = _stats(capsys, [one, two])
    # Command rows establish precheck activity even with nothing shown (§9.9).
    assert data["command_firings"] == 2
    assert data["total_firings"] == 1
    assert data["edits_observed"] == 0
    study = _only(data)
    assert study["arms"]["held_out"]["F"] == study["arms"]["treated"]["F"] == 1


def test_the_same_target_cannot_transfer_violations_across_sessions(repo, capsys):
    shown = _pre(repo, "treated", call="shown", session=B)
    hidden = _pre(repo)
    rows = [shown, hidden, _post(hidden)]
    data = _stats(capsys, rows)
    # Compliance uses an earlier armed showing on this target, in any session.
    assert data["compliance"]["F"] == data["compliance"]["V"] == 1
    assert _only(data)["arms"] == {"treated": {"F": 1, "V": 0}, "held_out": {"F": 1, "V": 1}}
    assert _only(_stats(capsys, rows[1:]))["arms"]["held_out"]["V"] == 1


def test_legacy_unknown_is_distinct_from_no_experiment_and_unassigned(repo, capsys):
    old = _pre(repo, "treated", call="old")
    old.pop("holdout")
    off = _pre(repo, "treated", call="off", holdout={})
    unassigned = _pre(repo, "unassigned", session=None)
    rows = [old, off, unassigned, _post(unassigned), _post(unassigned, edit_id="another")]
    study = _only(_stats(capsys, rows))
    assert study["arm_unknown"] == 1
    assert study["unassigned"] == {"F": 1, "V": 1}
    assert study["arms"] == {"treated": {"F": 0, "V": 0}, "held_out": {"F": 0, "V": 0}}


def test_legacy_armed_rows_predating_anchor_kind_are_still_unknown(repo, capsys):
    old = {"repo": repo, "scar_ids": [7], "armed_ids": [7], "ts": "2026-08-01T00:00:00"}
    study = _only(_stats(capsys, [old, _pre(repo)]))
    assert study["arm_unknown"] == 1
    assert study["arms"]["held_out"]["F"] == 1


def test_another_sessions_first_delivery_cannot_move_a_firing_before_its_verdict(
        repo, capsys):
    one = _pre(repo)
    two = _pre(repo, session=B, ts="2026-08-30T09:00:02")
    verdict = _post(two, ts="2026-08-30T09:00:01")
    for rows in ([one, verdict, two], [two, one, verdict]):
        study = _only(_stats(capsys, rows))
        assert study["arms"]["held_out"] == {"F": 2, "V": 0}


def test_only_armed_exposures_count_and_later_calls_can_violate(repo, capsys):
    pre = _pre(repo)
    rows = [pre, _pre(repo, call="replay"), _pre(repo, call="unarmed", armed=False),
            _post(pre, edit_id="later", target="other.py"), _post(pre, violation_ids=[])]
    assert _only(_stats(capsys, rows))["arms"]["held_out"] == {"F": 2, "V": 1}


def test_duplicate_deliveries_with_different_demotion_metadata_count_once(repo, capsys):
    pre = _pre(repo, "treated")
    post = _post(pre)
    rows = [pre, pre, {**pre, "demoted_ids": [7]}, post, post, {**post, "demoted_ids": []}]
    data = _stats(capsys, rows)
    assert _only(data)["arms"]["treated"] == {"F": 1, "V": 1}
    assert data["compliance"]["F"] == data["compliance"]["V"] == 2


def test_legacy_duplicate_that_showed_the_scar_rules_out_a_control(repo, capsys):
    hidden = _pre(repo)
    shown = _pre(repo, "treated")
    shown.pop("holdout")
    for pair in ([hidden, shown], [shown, hidden]):
        data = _stats(capsys, [*pair, _post(hidden)])
        assert data["compliance"]["F"] == 1
        study = _only(data)
        assert study["arm_unknown"] == 1
        assert study["arms"]["held_out"] == study["arms"]["treated"] == {"F": 0, "V": 0}


@pytest.mark.parametrize(("arm", "fields"), [
    ("held_out", {"armed_ids": [7]}),
    ("treated", {"scar_ids": []}),
    ("treated", {"armed_ids": []}),
    ("unassigned", {"scar_ids": [], "armed_ids": [], "session": None}),
])
def test_an_inconsistent_showing_cannot_be_evidence_for_an_arm(repo, capsys, arm, fields):
    row = _pre(repo, arm, **fields)
    study = _only(_stats(capsys, [row, _post(row)]))
    assert study["arm_unknown"] == 1
    assert study["arms"]["held_out"] == study["arms"]["treated"] == study["unassigned"] == {
        "F": 0, "V": 0}


def test_a_conflicting_delivery_cannot_borrow_an_earlier_control_assignment(repo, capsys):
    first = _pre(repo, call="first")
    hidden = _pre(repo)
    shown = _pre(repo, "treated")
    shown.pop("holdout")
    rows = [first, _post(first, ts=first["ts"]), hidden, shown, _post(hidden)]
    study = _only(_stats(capsys, rows))
    assert study["arm_unknown"] == 1
    assert study["arms"]["held_out"] == {"F": 1, "V": 1}


@pytest.mark.parametrize("changes", [
    {"arm": "treated"}, {"pin": "c" * 64}, {"armed": False}, {"holdout": {}},
])
def test_disagreeing_deliveries_are_never_attributed_by_arrival_order(repo, capsys, changes):
    a, b = _pre(repo), _pre(repo, **changes)
    for pair in ([a, b], [b, a]):
        study = _only(_stats(capsys, [*pair, _post(a)]))
        assert study["arm_unknown"] == 1
        assert study["arms"] == {"treated": {"F": 0, "V": 0}, "held_out": {"F": 0, "V": 0}}


@pytest.mark.parametrize("changes", [{"session": B}, {"runtime": "claude-code"}])
def test_separate_sessions_can_reuse_an_edit_id_and_target(repo, capsys, changes):
    one = _pre(repo)
    two = _pre(repo, "treated", **changes)
    for pair in ([one, two], [two, one]):
        study = _only(_stats(capsys, [*pair, _post(two)]))
        assert study["arms"] == {"held_out": {"F": 1, "V": 0}, "treated": {"F": 1, "V": 1}}
        study = _only(_stats(capsys, [*pair, _post(two), _post(one)]))
        assert study["arms"]["held_out"] == study["arms"]["treated"] == {"F": 1, "V": 1}


def test_same_edit_id_in_a_later_session_gets_its_own_window(repo, capsys):
    one = _pre(repo)
    two = _pre(repo, session=B, ts="2026-09-01T09:00:00")
    post = _post(two, ts="2026-09-01T09:00:01")
    rows = [one, two, post]
    for args, violations in ((("--until", "2026-08-31"), 0), (("--since", "2026-09-01"), 1)):
        study = _only(_stats(capsys, rows, *args))
        assert study["arms"]["held_out"] == {"F": 1, "V": violations}


@pytest.mark.parametrize("session", [None, "", "unrelated", "z" * 64, [], False])
def test_missing_or_bad_session_keys_cannot_establish_an_arm(repo, capsys, session):
    row = _pre(repo, session=session)
    if session is not None:
        row["session_key"] = session
    study = _only(_stats(capsys, [row, _post(row)]))
    assert study["arm_unknown"] == 1
    assert study["arms"]["held_out"] == study["unassigned"] == {"F": 0, "V": 0}


def test_windsurf_can_join_by_session_without_collapsing_other_targets(repo, capsys):
    pre = _pre(repo, runtime="windsurf", call=None)
    rows = [pre, pre, {**pre, "target": "b.py"}, _post(pre)]
    assert _only(_stats(capsys, rows))["arms"]["held_out"] == {"F": 2, "V": 1}


def test_windsurf_expired_retry_does_not_reappear_in_a_later_window(repo, capsys):
    first = _pre(repo, runtime="windsurf", call=None)
    retry = {**first, "ts": "2026-08-31T09:00:01"}
    rows = [first, retry, _post(retry, ts="2026-08-31T09:00:02")]
    assert _only(_stats(capsys, rows))["arms"]["held_out"] == {"F": 1, "V": 1}
    assert _only(_stats(capsys, rows, "--until", "2026-08-30"))["arms"]["held_out"]["F"] == 1
    assert _stats(capsys, rows, "--since", "2026-08-31")["holdout"]["active"] is False
    # A new scar in the same retry still belongs to the second day.
    fresh = _pre(repo, sid=8, runtime="windsurf", call=None)
    retry["holdout"] = {**retry["holdout"], **fresh["holdout"]}
    study = _only(_stats(capsys, rows, "--since", "2026-08-31"))
    assert study["id"] == 8 and study["arms"]["held_out"] == {"F": 1, "V": 0}


def test_windsurf_disagreeing_pins_on_a_retry_cannot_verify_the_plan(repo, capsys):
    first = _pre(repo, runtime="windsurf", call=None)
    retry = _pre(repo, runtime="windsurf", call=None, pin="a" * 64)
    study = _only(_stats(capsys, [first, retry, _post(first)]))
    assert study["prereg_ok"] is False
    assert study["arm_unknown"] == 1 and study["arms"]["held_out"] == {"F": 0, "V": 0}


def test_windsurf_scars_on_the_same_target_survive_other_calls_and_toggles(repo, capsys):
    one = _pre(repo, runtime="windsurf", call=None)
    two = _pre(repo, "treated", sid=8, runtime="windsurf", call=None)
    off = _pre(repo, "treated", runtime="windsurf", call=None, holdout={})
    rows = [one, _post(one), two, _post(two, violation_ids=[8]), off]
    studies = _stats(capsys, rows)["holdout"]["per_scar"]
    assert [s["id"] for s in studies] == [7, 8]
    assert studies[0]["arms"]["held_out"] == studies[1]["arms"]["treated"] == {"F": 1, "V": 1}
    assert not any(s["arm_unknown"] for s in studies)


@pytest.mark.parametrize("arm", ["treated", "held_out"])
@pytest.mark.parametrize("reverse", [True, False])
def test_delivery_window_uses_first_receipt_even_when_the_second_hint_is_shorter(
        repo, capsys, arm, reverse):
    first = _pre(repo, arm)
    second = {**first, "ts": "2026-08-30T09:00:01"}
    if arm == "treated":
        (first if reverse else second)["demoted_ids"] = [7]
    rows = [first, second, _post(first, ts="2026-08-30T09:00:02")]
    later = _stats(capsys, rows, "--since", second["ts"])
    assert later["holdout"] == {"active": False, "per_scar": []}
    earlier = _stats(capsys, rows, "--until", first["ts"])
    assert _only(earlier)["arms"][arm] == {"F": 1, "V": 0}


def test_only_earlier_in_window_exposures_can_credit_a_verdict(repo, capsys):
    pre = _pre(repo)
    verdict = _post(pre)
    rows = [pre, verdict]
    since = _stats(capsys, rows, "--since", verdict["ts"])
    assert since["holdout"] == {"active": False, "per_scar": []}
    until = _stats(capsys, rows, "--until", pre["ts"])
    assert _only(until)["arms"]["held_out"] == {"F": 1, "V": 0}
    equal = _post(pre, ts=pre["ts"])
    assert _only(_stats(capsys, [pre, equal]))["arms"]["held_out"]["V"] == 1
    assert _only(_stats(capsys, [equal, pre]))["arms"]["held_out"]["V"] == 0
    assert _only(_stats(capsys, [pre, _post(pre, ts="bad")]))["arms"]["held_out"]["V"] == 0


def test_repository_and_experiment_scopes_do_not_pool_or_guess(repo, tmp_path, capsys):
    other = str(tmp_path / "b")
    one = _pre(repo)
    two = _pre(repo, "treated", experiment="second", call="next", session=B)
    three = _pre(other, "treated")
    rows = [one, two, three, _post(one)]
    selected = _stats(capsys, rows, "--repo", other, "--repo", repo)["holdout"]
    groups = {(e["repo"], e["experiment"]): e["arms"] for e in selected["per_scar"]}
    assert len(groups) == 3
    assert groups[repo, "trial"]["held_out"] == {"F": 1, "V": 1}
    assert groups[repo, "second"]["treated"] == {"F": 1, "V": 0}
    assert groups[other, "trial"]["treated"] == {"F": 1, "V": 0}
    all_repos = _stats(capsys, rows, "--all-repos")
    assert {g["repo"]: len(g["holdout"]["per_scar"]) for g in all_repos["repos"]} == {
        repo: 2, other: 1}


def test_two_experiments_in_one_session_cannot_both_claim_the_same_violation(repo, capsys):
    one = _pre(repo)
    two = _pre(repo, experiment="other", call="second")
    rows = [one, two, _post(one, edit_id="later")]
    studies = _stats(capsys, rows)["holdout"]["per_scar"]
    assert len(studies) == 2
    assert all(e["arms"]["held_out"]["V"] == 0 for e in studies)


def test_preregistration_checks_only_an_explicit_file_and_hashes_its_exact_bytes(
        repo, tmp_path, capsys):
    plan = tmp_path / "plan.md"
    plan.write_bytes(PLAN)
    rows = [_pre(repo, prereg_file=str(plan))]
    assert _only(_stats(capsys, rows))["prereg_ok"] is None
    args = ("--prereg-file", str(plan))
    assert _only(_stats(capsys, rows, *args))["prereg_ok"] is True
    plan.write_bytes(PLAN.replace(b"\r\n", b"\n"))
    assert _only(_stats(capsys, rows, *args))["prereg_ok"] is False
    error = _stats(capsys, rows, "--prereg-file", str(tmp_path / "missing"), code=1)
    assert "--prereg-file" in error["error"]


def test_a_plan_path_in_an_untrusted_log_is_never_opened(repo, tmp_path, capsys, monkeypatch):
    plan = tmp_path / "private-plan.md"
    plan.write_bytes(PLAN)
    original = Path.open
    opened = []

    def track(path, *args, **kwargs):
        if path == plan:
            opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    row = _pre(repo, prereg_file=str(plan))
    row["holdout"]["7"]["prereg_file"] = str(plan)
    report = _only(_stats(capsys, [row]))
    assert report["prereg_ok"] is None and not opened
    assert str(plan) not in json.dumps(report)


def test_plan_hash_is_streamed(repo, tmp_path, capsys, monkeypatch):
    plan = tmp_path / "plan.md"
    data = PLAN * 100_000
    plan.write_bytes(data)
    original = Path.read_bytes

    def read_bytes(path):
        assert path != plan
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    row = _pre(repo, pin=hashlib.sha256(data).hexdigest())
    result = _stats(capsys, [row], "--prereg-file", str(plan))
    assert _only(result)["prereg_ok"] is True


def test_inconsistent_pins_are_reported_across_all_scars_in_the_experiment(repo, capsys):
    rows = [_pre(repo), _pre(repo, call="next", sid=8, pin="c" * 64)]
    studies = _stats(capsys, rows)["holdout"]["per_scar"]
    assert len(studies) == 2
    for item in studies:
        assert item["prereg_sha256"] == sorted([PIN, "c" * 64])
        assert item["prereg_ok"] is False


def test_a_bad_pin_only_counts_against_its_own_experiment(repo, capsys):
    rows = [_pre(repo, pin=None), _pre(repo, experiment="other", call="next", session=B)]
    studies = _stats(capsys, rows)["holdout"]["per_scar"]
    assert {item["experiment"]: item["arm_unknown"] for item in studies} == {
        "trial": 1, "other": 0}


@pytest.mark.parametrize("pin", [None, [], "short"])
def test_missing_or_invalid_fingerprint_is_unknown_and_invalidates_the_plan(repo, capsys, pin):
    pre = _pre(repo, pin=pin)
    if pin is None:
        pre["holdout"]["7"].pop("prereg_sha256")
    study = _only(_stats(capsys, [pre, _post(pre)]))
    assert study["prereg_ok"] is False and study["prereg_sha256"] == []
    assert study["arm_unknown"] == 1
    assert study["arms"]["held_out"] == {"F": 0, "V": 0}
