"""Candidate activity in reports (#536): aggregation, status/lint JSON, queue, gc.

`matched` counts shared-matcher matches on every runtime. It is not a firing
count (Windsurf logs an active scar only when it blocks).
"""
import json
import subprocess

import pytest

from scar import match, review
from scar.cli import main
from scar.config import Config
from scar.firing_log import candidate_activity_path
from scar.model import Scar
from scar.orphan import RepoContext
from scar.store import ScarStore, init_scars

CAND = """\
---
type: fence
title: Cand {n}
severity: low
confidence: 0.5
created: 2026-12-18
authors: ["claude-code"]
anchors:
{anchors}status: {status}
---

Body.
"""


def cand(store, name, anchors="  - path: payments/\n", status="candidate"):
    store.ensure_candidates_dir()
    (store.candidates_dir / name).write_text(CAND.format(n=name, anchors=anchors, status=status))
    return store.candidates_dir / name


@pytest.fixture
def store(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    init_scars(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return ScarStore(tmp_path, tmp_path / ".scars")


def fp_of(store, name):
    return match.anchor_fingerprint(
        next(s for p, s in store.shadow_candidates() if p.name == name))


def row(store, name, fp, ts, repo=None):
    return {"kind": "candidate", "ts": ts, "repo": repo or str(store.root),
            "target": "/t", "anchor_kind": "edit", "runtime": "claude-code",
            "candidates": [{"file": f"candidates/{name}", "anchors": fp,
                            "matched_by": ["path"]}]}


def write_rows(rows):
    p = candidate_activity_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def activity(store, rows, cfg=None, breadth_of=None):
    return {e["file"]: e for e in review.candidate_activity(
        store, rows, store.pending_candidates(), cfg or Config(), breadth_of)}


# ---- 4.1 aggregation -------------------------------------------------------

def test_counts_dates_and_zero_entries(store):
    cand(store, "a.md")
    cand(store, "b.md")
    fp = fp_of(store, "a.md")
    rows = [row(store, "a.md", fp, "2026-12-01T10:00:00"),
            row(store, "a.md", fp, "2026-12-03T10:00:00"),
            row(store, "a.md", fp, "2026-12-02T10:00:00")]
    got = activity(store, rows)
    a, b = got["candidates/a.md"], got["candidates/b.md"]
    assert (a["matched"], a["first_seen"], a["last_seen"]) == \
        (3, "2026-12-01T10:00:00", "2026-12-03T10:00:00")
    assert (b["matched"], b["first_seen"], b["last_seen"]) == (0, None, None)
    assert set(a) == {"file", "matched", "first_seen", "last_seen", "earlier_anchor_rows",
                      "threshold", "over_threshold", "breadth"}


def test_other_repo_removed_candidate_and_non_pending_are_ignored(store):
    cand(store, "a.md")
    cand(store, "gone.md")
    cand(store, "arch.md", status="archived")
    cand(store, "am.md", status="amendment", anchors="  - path: payments/\namends: 1\n")
    fp = fp_of(store, "a.md")
    rows = [row(store, "a.md", fp, "2026-12-01T10:00:00", repo="/elsewhere"),
            row(store, "gone.md", fp, "2026-12-01T10:00:00"),
            row(store, "arch.md", fp, "2026-12-01T10:00:00"),
            row(store, "am.md", fp, "2026-12-01T10:00:00")]
    (store.candidates_dir / "gone.md").unlink()
    got = activity(store, rows)
    assert sorted(got) == ["candidates/a.md"]
    assert got["candidates/a.md"]["matched"] == 0


def test_edited_anchors_move_old_rows_to_earlier_anchor_rows(store):
    cand(store, "a.md")
    old = fp_of(store, "a.md")
    cand(store, "a.md", anchors="  - path: payments/retry/\n")
    new = fp_of(store, "a.md")
    assert old != new
    rows = [row(store, "a.md", old, "2026-12-01T10:00:00"),
            row(store, "a.md", old, "2026-12-02T10:00:00"),
            row(store, "a.md", new, "2026-12-05T10:00:00")]
    e = activity(store, rows)["candidates/a.md"]
    assert (e["matched"], e["earlier_anchor_rows"], e["first_seen"]) == \
        (1, 2, "2026-12-05T10:00:00")


def test_malformed_rows_are_tolerated_not_counted(store):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    rows = [{"kind": "candidate"}, {"kind": "candidate", "repo": str(store.root),
                                    "candidates": "nope"},
            {"kind": "candidate", "repo": str(store.root), "candidates": [None, 3]},
            row(store, "a.md", fp, "2026-12-01T10:00:00")]
    assert activity(store, rows)["candidates/a.md"]["matched"] == 1


@pytest.mark.parametrize("matched,threshold,over", [
    (10, 10, True), (9, 10, False), (50, 0, False)])
def test_threshold_and_over_threshold(store, matched, threshold, over):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    rows = [row(store, "a.md", fp, f"2026-12-01T10:00:{i % 60:02d}") for i in range(matched)]
    e = activity(store, rows, Config(candidate_review_after_matches=threshold))["candidates/a.md"]
    assert (e["threshold"], e["over_threshold"]) == (threshold, over)


def test_unreadable_config_gives_null_threshold(store):
    cand(store, "a.md")
    e = {x["file"]: x for x in review.candidate_activity(
        store, [], store.pending_candidates(), None)}["candidates/a.md"]
    assert (e["threshold"], e["over_threshold"]) == (None, None)


def test_breadth_comes_from_the_callback_and_is_null_without_it(store):
    cand(store, "a.md")
    assert activity(store, [])["candidates/a.md"]["breadth"] is None
    got = activity(store, [], breadth_of=lambda scar, rel: [{"anchor": "x"}])
    assert got["candidates/a.md"]["breadth"] == [{"anchor": "x"}]


# ---- 4.3 anchor_breadth ----------------------------------------------------

def _ctx(n, **contents):
    paths = [f"src/f{i}.py" for i in range(n)]
    return RepoContext(tracked_paths=paths, file_contents=contents)


def test_anchor_breadth_is_none_below_twenty_files_or_without_git():
    s = Scar(path_anchors=["src/"])
    assert match.anchor_breadth(s, _ctx(19), "x.md") is None
    assert match.anchor_breadth(s, None, "x.md") is None


def test_anchor_breadth_measures_path_and_pattern_anchors():
    s = Scar(path_anchors=["src/f1"], pattern_anchors=["TODO"])
    ctx = _ctx(20, **{"src/f3.py": "TODO", "src/f4.py": "TODO"})
    b = match.anchor_breadth(s, ctx, "x.md")
    kinds = {x.kind: x for x in b}
    assert (kinds["path"].covered, kinds["path"].tracked) == (11, 20)   # f1, f10..f19
    assert kinds["path"].share == pytest.approx(11 / 20)
    assert (kinds["pattern"].covered, kinds["pattern"].anchor) == (2, "TODO")


def test_pattern_breadth_excludes_the_scars_own_file():
    s = Scar(pattern_anchors=["TODO"])
    ctx = _ctx(20, **{"src/f0.py": "TODO", "x.md": "TODO"})
    ctx.tracked_paths.append("x.md")
    (b,) = match.anchor_breadth(s, ctx, "x.md")
    assert b.covered == 1


def test_a_scar_with_only_command_anchors_measures_an_empty_list():
    assert match.anchor_breadth(Scar(command_anchors=["git push"]), _ctx(20), "x.md") == []


# ---- 4.4 / 4.5 status and lint JSON ----------------------------------------

def _json(capsys, *argv):
    rc = main([*argv, "--json"])
    return rc, json.loads(capsys.readouterr().out)


def test_status_and_lint_json_gain_candidate_activity(store, capsys):
    cand(store, "a.md")
    cand(store, "b.md")
    fp = fp_of(store, "a.md")
    write_rows([row(store, "a.md", fp, f"2026-12-01T10:00:0{i}") for i in range(3)])
    rc, st = _json(capsys, "status")
    assert rc == 0
    by = {e["file"]: e for e in st["candidate_activity"]}
    assert by["candidates/a.md"]["matched"] == 3 and by["candidates/b.md"]["matched"] == 0
    assert by["candidates/a.md"]["threshold"] == 10
    assert by["candidates/a.md"]["over_threshold"] is False
    assert by["candidates/a.md"]["breadth"] is None            # < 20 tracked files
    assert st["counts"]["candidate_activity_over_threshold"] == 0
    for old in ("active", "candidates", "amendments", "firing_review", "counts"):
        assert old in st
    _, ln = _json(capsys, "lint")
    assert {e["file"] for e in ln["candidate_activity"]} == {"candidates/a.md", "candidates/b.md"}
    assert "candidate_activity_over_threshold" not in ln.get("counts", {})


def test_over_threshold_counts_and_config_key(store, capsys):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": 2}')
    write_rows([row(store, "a.md", fp, f"2026-12-01T10:00:0{i}") for i in range(2)])
    _, st = _json(capsys, "status")
    assert st["candidate_activity"][0]["over_threshold"] is True
    assert st["counts"]["candidate_activity_over_threshold"] == 1


def test_an_invalid_threshold_key_shows_null_in_status_and_an_error_in_lint(store, capsys):
    cand(store, "a.md")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": "x"}')
    _, st = _json(capsys, "status")
    e = st["candidate_activity"][0]
    assert (e["threshold"], e["over_threshold"]) == (None, None)
    rc, ln = _json(capsys, "lint")
    errs = [f for f in ln["findings"] if f["level"] == "error"]
    assert rc == 1
    assert any("candidate_review_after_matches" in f["message"]
               and f["file"].endswith("config.json") for f in errs)


def test_promote_is_not_blocked_by_a_bad_preference_key(store, capsys):
    cand(store, "a.md", anchors="  - path: payments/\nevidence:\n  - commit: aaa1111\n")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": "x"}')
    rc = main(["promote", "a.md", "--reviewer", "t"])
    out = capsys.readouterr()
    assert rc == 0, out.out + out.err
    assert any(p.name.startswith("0001-") for p in store.scars_dir.glob("*.md"))


def test_unreadable_config_gives_null_threshold_in_status(store, capsys):
    cand(store, "a.md")
    (store.scars_dir / "config.json").write_text("{not json")
    _, st = _json(capsys, "status")
    e = st["candidate_activity"][0]
    assert (e["threshold"], e["over_threshold"]) == (None, None)
    assert st["counts"]["candidate_activity_over_threshold"] == 0


def _no_state(monkeypatch):
    from scar import firing_log, state
    monkeypatch.setattr(firing_log, "state_dir", lambda: state.NO_STATE)


def test_no_state_is_not_measured_not_a_zero(store, capsys, monkeypatch):
    cand(store, "a.md")
    _no_state(monkeypatch)
    rc, st = _json(capsys, "status")
    (e,) = st["candidate_activity"]
    assert rc == 0
    assert (e["matched"], e["over_threshold"], e["first_seen"], e["last_seen"]) == \
        (None, None, None, None)
    assert e["not_measured"] == "no_state"
    assert e["threshold"] == 10
    # over threshold among measured entries is unknowable here: null, not 0
    assert st["counts"]["candidate_activity_over_threshold"] is None
    _, ln = _json(capsys, "lint")
    assert ln["candidate_activity"] == st["candidate_activity"]


def test_not_measured_is_absent_when_measured(store, capsys):
    cand(store, "a.md")
    _, st = _json(capsys, "status")
    (e,) = st["candidate_activity"]
    assert "not_measured" not in e
    assert e["matched"] == 0                       # a real state dir, no rows: honest zero
    assert st["counts"]["candidate_activity_over_threshold"] == 0


def test_aggregation_takes_measured_as_an_input(store):
    cand(store, "a.md")
    (e,) = review.candidate_activity(store, [], store.pending_candidates(), Config(),
                                     measured=False)
    assert e["not_measured"] == "no_state" and e["matched"] is None
    (e,) = review.candidate_activity(store, [], store.pending_candidates(), Config())
    assert "not_measured" not in e and e["matched"] == 0


def test_no_state_plain_line_has_no_number_and_the_queue_has_no_row(
        store, capsys, monkeypatch):
    cand(store, "a.md")
    _no_state(monkeypatch)
    main(["status"])
    out = capsys.readouterr().out
    assert "  candidate a.md: not measured (Scar writes no state on this machine)" in out
    main(["lint"])
    assert "candidate a.md: not measured (Scar writes no state on this machine)" in \
        capsys.readouterr().out
    assert "- [ ] candidate" not in _queue(capsys)


def test_lint_warns_on_a_broad_candidate_without_changing_the_exit_code(store, capsys):
    for i in range(30):
        (store.root / f"f{i}.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=store.root, check=True)
    cand(store, "broad.md", anchors="  - path: f\n")
    rc, ln = _json(capsys, "lint")
    msgs = [f["message"] for f in ln["findings"] if f["file"].endswith("broad.md")]
    assert any("matches" in m and "too broad" in m for m in msgs)
    assert rc == 0
    e = ln["candidate_activity"][0]
    assert e["breadth"][0]["kind"] == "path" and e["breadth"][0]["covered"] == 30


def test_plain_status_and_lint_name_the_count_for_what_it_measures(store, capsys):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    write_rows([row(store, "a.md", fp, "2026-12-01T10:00:00"),
                row(store, "a.md", fp, "2026-12-02T10:00:00")])
    main(["status"])
    out = capsys.readouterr().out
    assert "candidate a.md: matched 2 times (first 2026-12-01, last 2026-12-02)" in out
    assert "would have fired" not in out
    main(["lint"])
    assert "matched 2 times" in capsys.readouterr().out


# ---- 4.6 review queue ------------------------------------------------------

def _queue(capsys):
    main(["lint", "--review-queue"])
    return capsys.readouterr().out


def test_queue_row_only_at_or_over_the_threshold(store, capsys):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": 3}')
    write_rows([row(store, "a.md", fp, f"2026-12-0{i + 1}T10:00:00") for i in range(2)])
    assert "candidate" not in _queue(capsys).split("\n\n")[0]
    write_rows([row(store, "a.md", fp, f"2026-12-0{i + 1}T10:00:00") for i in range(3)])
    out = _queue(capsys)
    line = next(x for x in out.splitlines() if x.startswith("- [ ] candidate"))
    assert line.startswith("- [ ] candidate `a.md`: matched 3 times (first 2026-12-01, last 2026-12-03)")
    assert "`scar promote a.md`" in line and "scar archive a.md" in line
    assert "would have fired" not in out
    assert "fired" not in line


def test_queue_row_is_off_when_the_threshold_is_zero(store, capsys):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": 0}')
    write_rows([row(store, "a.md", fp, "2026-12-01T10:00:00")] * 30)
    assert "- [ ] candidate" not in _queue(capsys)


def test_queue_row_is_absent_on_a_fresh_checkout(store, capsys):
    cand(store, "a.md")
    assert "- [ ] candidate" not in _queue(capsys)


def test_queue_names_the_file_in_a_code_span_and_never_the_anchor_text(store, capsys):
    cand(store, "x `y` @user #7.md", anchors="  - path: SECRET-ANCHOR/\n")
    fp = fp_of(store, "x `y` @user #7.md")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": 1}')
    write_rows([row(store, "x `y` @user #7.md", fp, "2026-12-01T10:00:00")])
    out = _queue(capsys)
    assert "SECRET-ANCHOR" not in out
    assert "``x `y` @user #7.md``" in out
    assert "\u2014" not in out


def test_queue_tail_says_candidate_counts_are_local(store, capsys):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    (store.scars_dir / "config.json").write_text('{"candidate_review_after_matches": 1}')
    write_rows([row(store, "a.md", fp, "2026-12-01T10:00:00")])
    out = _queue(capsys)
    assert "Candidate match counts come from this machine's log and are empty in CI." in out


# ---- 4.7 gc ----------------------------------------------------------------

def test_gc_truncates_the_candidate_file_apart_from_the_firing_log(store, capsys):
    cand(store, "a.md")
    state = store.root / "state"
    state.mkdir()
    fl = state / "firing-log.jsonl"
    fl.write_text("".join(json.dumps({"scar_ids": [1], "repo": "r"}) + "\n" for _ in range(5)))
    write_rows([row(store, "a.md", "f" * 12, f"2026-12-01T10:00:{i:02d}") for i in range(8)])
    before = fl.read_text()
    assert main(["gc", "--max-firings", "100", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dropped_candidate_rows"] == 0 and out["dropped_firings"] == 0
    assert main(["gc", "--max-firings", "3", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dropped_candidate_rows"] == 5
    assert out["dropped_firings"] == 2
    kept = candidate_activity_path().read_text().splitlines()
    assert len(kept) == 3 and json.loads(kept[-1])["ts"].endswith(":07")
    head, *rows = fl.read_text().splitlines()
    assert json.loads(head)["kind"] == "rollup"  # the trimmed counts (#544)
    assert rows == before.splitlines()[-3:]


def test_gc_dry_run_leaves_the_candidate_file_alone(store, capsys):
    cand(store, "a.md")
    write_rows([row(store, "a.md", "f" * 12, "2026-12-01T10:00:00")] * 6)
    before = candidate_activity_path().read_text()
    assert main(["gc", "--max-firings", "2", "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["dropped_candidate_rows"] == 4
    assert candidate_activity_path().read_text() == before


# ---- review fix 5: one recorded tool call is one match ---------------------

def _with_edit_id(r, edit_id, target="/t"):
    r = dict(r)
    if edit_id is not None:
        r["edit_id"] = edit_id
    r["target"] = target
    return r


def test_the_same_tool_call_through_two_channels_counts_once(store):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    base = row(store, "a.md", fp, "2026-12-01T10:00:00")
    rows = [_with_edit_id(base, "call-1"), _with_edit_id(base, "call-1")]
    assert activity(store, rows)["candidates/a.md"]["matched"] == 1


def test_different_edit_ids_or_targets_count_apart(store):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    base = row(store, "a.md", fp, "2026-12-01T10:00:00")
    rows = [_with_edit_id(base, "call-1"), _with_edit_id(base, "call-2"),
            _with_edit_id(base, "call-1", target="/other")]
    assert activity(store, rows)["candidates/a.md"]["matched"] == 3


@pytest.mark.parametrize("missing", [None, ""])
def test_rows_without_an_edit_id_never_merge(store, missing):
    cand(store, "a.md")
    fp = fp_of(store, "a.md")
    base = row(store, "a.md", fp, "2026-12-01T10:00:00")
    base = _with_edit_id(base, missing)
    base["edit_id"] = missing if missing is not None else base.get("edit_id")
    if missing is None:
        base.pop("edit_id", None)
    assert activity(store, [base, dict(base)])["candidates/a.md"]["matched"] == 2


def test_a_different_candidate_set_is_a_different_call(store):
    cand(store, "a.md")
    cand(store, "b.md")
    fp_a, fp_b = fp_of(store, "a.md"), fp_of(store, "b.md")
    one = _with_edit_id(row(store, "a.md", fp_a, "2026-12-01T10:00:00"), "c1")
    both = _with_edit_id(row(store, "a.md", fp_a, "2026-12-01T10:00:00"), "c1")
    both["candidates"].append({"file": "candidates/b.md", "anchors": fp_b,
                               "matched_by": ["path"]})
    assert activity(store, [one, both])["candidates/a.md"]["matched"] == 2


def test_the_same_payload_fed_twice_to_precheck_counts_once(store, capsys, monkeypatch):
    import io
    cand(store, "a.md")
    (store.root / "payments").mkdir()
    payload = {"tool_use_id": "tu-1", "tool_input": {
        "file_path": str(store.root / "payments" / "x.py"), "new_string": "x"}}
    for _ in range(2):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert main(["hook", "precheck"]) == 0
    capsys.readouterr()
    _, st = _json(capsys, "status")
    assert st["candidate_activity"][0]["matched"] == 1


def test_call_identity_lives_with_the_readers_and_cli_uses_it():
    from scar import cli, firing_log
    assert callable(firing_log.call_identity)
    assert not hasattr(cli, "_dedup_key")
    assert firing_log.call_identity({"edit_id": ""}) is None
    assert firing_log.call_identity({}) is None
    assert firing_log.call_identity({"edit_id": "x", "repo": "r"}) is not None


# ---- review fix 8: one bad regex does not hide the rest of the breadth ------

def test_anchor_breadth_skips_only_the_unrunnable_pattern(monkeypatch):
    s = Scar(path_anchors=["src/"], pattern_anchors=["(a+)+$", "TODO"])
    ctx = _ctx(20, **{"src/f3.py": "TODO"})
    seen = []
    real = match._pattern_anchor_matches

    def spy(pattern, text, limit=match.MAX_ANCHOR_SCAN):
        seen.append(pattern)
        return real(pattern, text, limit)
    monkeypatch.setattr(match, "_pattern_anchor_matches", spy)
    got = match.anchor_breadth(s, ctx, "x.md")
    assert [(b.kind, b.anchor) for b in got] == [("path", "src/"), ("pattern", "TODO")]
    assert "(a+)+$" not in seen


def test_an_active_scar_with_a_bad_regex_keeps_its_path_breadth_warning(store, capsys):
    for i in range(30):
        (store.root / f"f{i}.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=store.root, check=True)
    (store.scars_dir / "0001-broad.fence.md").write_text(
        "---\nid: 1\ntype: fence\ntitle: Broad\nseverity: low\nconfidence: 0.5\n"
        "created: 2026-12-18\nauthors: [a]\nanchors:\n  - path: f\n  - pattern: '(a+)+$'\n"
        "evidence:\n  - commit: aaa1111\nstatus: active\n---\n\nBody.\n")
    _, ln = _json(capsys, "lint")
    msgs = [f["message"] for f in ln["findings"] if "0001-broad" in f["file"]]
    assert ("path anchor 'f' matches 91% of tracked files (30/33): too broad to "
            "discriminate; narrow it to the files the scar actually protects") in msgs
