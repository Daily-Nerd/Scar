"""Origin follows the exact edit that produced a verdict (#561).

Compliance has a different question. Any earlier armed firing for that scar
on the same target is enough for V, even when the origin cannot be joined.
"""
import json

import pytest

from scar import cli
from scar.cli import main


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "a"
    (root / ".scars").mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path))
    return str(root.resolve())


def _stats(tmp_path, capsys, rows, *args):
    (tmp_path / "firing-log.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert main(["stats", "--json", *args]) == 0
    return json.loads(capsys.readouterr().out)


def _pre(repo, **changes):
    return {"repo": repo, "runtime": "claude-code", "target": "a.py", "edit_id": "e1",
            "ts": "2026-08-30T09:00:00", "anchor_kind": "edit", "verdict_expected": True,
            "scar_ids": [1], "armed_ids": [1], "violation_origin": {"1": "introduced"},
            **changes}


def _verdict(repo, **changes):
    return {"repo": repo, "runtime": "claude-code", "target": "a.py", "edit_id": "e1",
            "ts": "2026-08-30T09:00:01", "verdict_observed": True, "violation_ids": [1],
            "violation_origin_version": 1, **changes}


def _counts(repo, sid=1, **counts):
    return {"repo": repo, "id": sid, "introduced": 0, "inherited": 0,
            "unknown": 0, "unjoined": 0, **counts}


def test_two_edits_keep_every_existing_stat_and_split_origins(repo, tmp_path, capsys):
    rows = [_pre(repo, violation_origin={"1": "inherited"}), _verdict(repo),
            _pre(repo, target="b.py", edit_id="e2"), _verdict(repo, target="b.py", edit_id="e2")]
    before = _stats(tmp_path, capsys, [
        {k: v for k, v in row.items() if k not in ("violation_origin", "violation_origin_version")}
        for row in rows])
    after = _stats(tmp_path, capsys, rows)
    assert before.pop("violation_origin") == {"per_scar": []}
    assert after.pop("violation_origin") == {"per_scar": [
        _counts(repo, introduced=1, inherited=1)]}
    assert after["compliance"]["V"] == 2
    assert after == before


def test_codex_duplicates_collapse_but_same_edit_on_another_path_is_unjoined(
        repo, tmp_path, capsys):
    # One winning precheck per scar in a patch. Posttool reports on both files.
    rows = [_pre(repo, runtime="codex", violation_origin={"1": "inherited"}),
            _verdict(repo, runtime="codex"), _verdict(repo, runtime="codex", target="b.py")]
    data = _stats(tmp_path, capsys, rows + rows)
    assert data["violation_origin"]["per_scar"] == [_counts(repo, inherited=1, unjoined=1)]
    assert data["compliance"]["V"] == 1


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("changes", [
    {"violation_origin": {"1": "inherited"}},
    {"session_key": "b" * 64},
    {"runtime": "codex"},
])
def test_conflicting_precheck_deliveries_never_choose_the_first_origin(
        repo, tmp_path, capsys, reverse, changes):
    pre = _pre(repo, session_key="a" * 64)
    pair = [pre, {**pre, **changes}]
    if reverse:
        pair.reverse()
    data = _stats(tmp_path, capsys, pair + [_verdict(repo, session_key="a" * 64)])
    assert data["violation_origin"]["per_scar"] == [_counts(repo, unjoined=1)]
    assert data["compliance"]["F"] == data["compliance"]["V"] == 1


def test_disagreement_on_one_scar_does_not_hide_a_second_origin(repo, tmp_path, capsys):
    first = _pre(repo, scar_ids=[1, 2], armed_ids=[1, 2],
                 violation_origin={"1": "introduced", "2": "inherited"})
    other = {**first, "violation_origin": {"1": "unknown", "2": "inherited"}}
    data = _stats(tmp_path, capsys, [first, other, _verdict(repo, violation_ids=[1, 2])])
    assert data["violation_origin"]["per_scar"] == [
        _counts(repo, unjoined=1), _counts(repo, 2, inherited=1)]


@pytest.mark.parametrize("reverse", [False, True])
def test_two_hook_versions_delivering_the_same_call_share_one_label(
        repo, tmp_path, capsys, reverse):
    legacy_pre = _pre(repo)
    legacy_pre.pop("violation_origin")
    legacy_post = _verdict(repo)
    legacy_post.pop("violation_origin_version")
    before = [legacy_pre, _pre(repo)]
    after = [legacy_post, _verdict(repo)]
    if reverse:
        before.reverse()
        after.reverse()
    data = _stats(tmp_path, capsys, before + after)
    assert data["violation_origin"]["per_scar"] == [_counts(repo, introduced=1)]
    assert data["compliance"]["V"] == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_versioned_verdict_survives_duplicate_legacy_delivery(
        repo, tmp_path, capsys, reverse, monkeypatch):
    reads = []
    reader = cli.read_firing_log_and_rollups

    def counted(path):
        reads.append(path)
        return reader(path)

    monkeypatch.setattr(cli, "read_firing_log_and_rollups", counted)
    legacy = _verdict(repo)
    legacy.pop("violation_origin_version")
    pair = [legacy, _verdict(repo)]
    if reverse:
        pair.reverse()
    data = _stats(tmp_path, capsys, [_pre(repo)] + pair)
    assert len(reads) == 1
    assert data["violation_origin"]["per_scar"] == [_counts(repo, introduced=1)]
    assert data["compliance"]["V"] == 1


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("changes", [{"session_key": "b" * 64}, {"runtime": "codex"}])
def test_conflicting_verdict_deliveries_count_one_unjoined_violation(
        repo, tmp_path, capsys, reverse, changes):
    verdict = _verdict(repo, session_key="a" * 64)
    pair = [verdict, {**verdict, **changes}]
    if reverse:
        pair.reverse()
    data = _stats(tmp_path, capsys, [_pre(repo, session_key="a" * 64)] + pair)
    assert data["violation_origin"]["per_scar"] == [_counts(repo, unjoined=1)]


@pytest.mark.parametrize("reverse", [False, True])
def test_verdict_demotion_metadata_cannot_duplicate_an_origin_or_rewrite_compliance(
        repo, tmp_path, capsys, reverse):
    pair = [_verdict(repo), _verdict(repo, demoted_ids=[1])]
    if reverse:
        pair.reverse()
    data = _stats(tmp_path, capsys, [_pre(repo)] + pair)
    # The historical identity distinguishes these two rows. Keep that feed.
    assert data["compliance"]["V"] == data["verdicts_observed"] == 2
    assert data["violation_origin"]["per_scar"] == [_counts(repo, introduced=1)]


def test_unknown_prior_is_distinct_from_unjoinable_windsurf(repo, tmp_path, capsys):
    notebook = [_pre(repo, violation_origin={"1": "unknown"}), _verdict(repo)]
    windsurf = [_pre(repo, violation_origin={"1": "unknown"}), _verdict(repo)]
    for row in windsurf:
        row.pop("edit_id")
        row.update(runtime="windsurf", session_key="a" * 64)
    # A session alone cannot collapse two calls without edit ids.
    data = _stats(tmp_path, capsys, notebook + windsurf + windsurf)
    assert data["violation_origin"]["per_scar"] == [_counts(repo, unknown=1, unjoined=2)]


def test_only_observed_version_one_violations_count_in_a_mixed_log(repo, tmp_path, capsys):
    old = _verdict(repo, edit_id="old")
    old.pop("violation_origin_version")
    rows = [old, _pre(repo), _verdict(repo), _verdict(repo, edit_id="clean", violation_ids=[]),
            _verdict(repo, edit_id="silent", verdict_observed=False),
            _verdict(repo, edit_id="malformed", violation_ids={"1": True}),
            _pre(repo, edit_id="no-verdict")]
    rows += [_verdict(repo, edit_id=f"bad-{i}", violation_origin_version=version)
             for i, version in enumerate((True, 1.0, "1", 2, None, []))]
    assert _stats(tmp_path, capsys, rows)["violation_origin"]["per_scar"] == [
        _counts(repo, introduced=1)]


@pytest.mark.parametrize("pre,verdict", [
    ({"session_key": "a" * 64}, {"session_key": "a" * 64}),
    ({"session_key": "a" * 64}, {}),
    ({}, {"session_key": "a" * 64}),
])
def test_matching_or_missing_session_keys_do_not_conflict(repo, tmp_path, capsys, pre, verdict):
    rows = [_pre(repo, **pre), _verdict(repo, **verdict)]
    assert _stats(tmp_path, capsys, rows)["violation_origin"]["per_scar"] == [
        _counts(repo, introduced=1)]


def test_match_by_scar_and_count_each_valid_id_once(repo, tmp_path, capsys):
    rows = [_pre(repo, scar_ids=[1, 2, 3], armed_ids=[1, 2],
                 violation_origin={"1": "introduced", "2": "inherited", "3": "unknown"}),
            _verdict(repo, violation_ids=[2, 1, 2, 3, 4, False, "5", -1, 0, []])]
    assert _stats(tmp_path, capsys, rows)["violation_origin"]["per_scar"] == [
        _counts(repo, introduced=1), _counts(repo, 2, inherited=1),
        _counts(repo, 3, unjoined=1), _counts(repo, 4, unjoined=1)]


@pytest.mark.parametrize("pre,verdict", [
    ({"runtime": "codex"}, {}),
    ({}, {"edit_id": "another"}),
    ({"edit_id": ""}, {"edit_id": ""}),
    ({"session_key": "a" * 64}, {"session_key": "b" * 64}),
    ({"session_key": []}, {"session_key": []}),
    ({"verdict_observed": True}, {}),
    ({"anchor_kind": "command"}, {}),
    ({"violation_origin": {}}, {}),
    ({"violation_origin": {"1": "invalid"}}, {}),
    ({"violation_origin": {"1": []}}, {}),
    ({"violation_origin": []}, {}),
    ({"armed_ids": None}, {}),
    ({"target": []}, {"target": []}),
    ({"runtime": None}, {"runtime": None}),
    ({}, {"edit_id": {}}),
])
def test_missing_invalid_or_conflicting_links_are_unjoined(repo, tmp_path, capsys, pre, verdict):
    rows = [_pre(repo, **pre), _verdict(repo, **verdict)]
    assert _stats(tmp_path, capsys, rows)["violation_origin"]["per_scar"] == [
        _counts(repo, unjoined=1)]


def test_two_different_prechecks_after_dedup_make_the_link_ambiguous(repo, tmp_path, capsys):
    rows = [_pre(repo), _pre(repo, scar_ids=[1, 2], violation_origin={"1": "inherited"}),
            _verdict(repo)]
    assert _stats(tmp_path, capsys, rows)["violation_origin"]["per_scar"] == [
        _counts(repo, unjoined=1)]


def test_join_after_windowing_preserves_verdict_only_observations(repo, tmp_path, capsys):
    rows = [_pre(repo), _verdict(repo)]
    since = _stats(tmp_path, capsys, rows, "--since", "2026-08-30T09:00:01")
    assert since["violation_origin"]["per_scar"] == [_counts(repo, unjoined=1)]
    assert since["compliance"]["V"] == 0
    until = _stats(tmp_path, capsys, rows, "--until", "2026-08-30T09:00:00")
    assert until["violation_origin"]["per_scar"] == []


def test_duplicate_delivery_cannot_restore_a_precheck_filtered_out_of_the_window(
        repo, tmp_path, capsys):
    second = "2026-08-30T09:00:01"
    rows = [_pre(repo), _pre(repo, ts=second), _verdict(repo, ts=second)]
    data = _stats(tmp_path, capsys, rows, "--since", second)
    assert data["compliance"]["F"] == data["compliance"]["V"] == 0
    assert data["verdicts_observed"] == 1
    assert data["violation_origin"]["per_scar"] == [_counts(repo, unjoined=1)]


def test_repo_scopes_never_join_or_pool_the_same_id_across_repos(repo, tmp_path, capsys):
    b, c = str(tmp_path / "b"), str(tmp_path / "c")
    rows = [_pre(repo), _verdict(repo), _verdict(b), _verdict(c)]
    a_count, b_count = _counts(repo, introduced=1), _counts(b, unjoined=1)
    scoped = _stats(tmp_path, capsys, rows, "--repo", b, "--repo", repo)
    assert scoped["violation_origin"]["per_scar"] == [a_count, b_count]
    all_repos = _stats(tmp_path, capsys, rows, "--all-repos")
    assert {g["repo"]: g["violation_origin"]["per_scar"] for g in all_repos["repos"]} == {
        repo: [a_count], b: [b_count], c: [_counts(c, unjoined=1)]}
    assert _stats(tmp_path, capsys, rows)["violation_origin"]["per_scar"] == [a_count]
