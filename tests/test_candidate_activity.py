"""Candidate activity (#536): the writer/reader split in firing_log.py.

Rows about a pending candidate go to their own file, through the one append
primitive the firing log also uses, and no firing-log reader ever sees them.
"""
import json

import pytest

from scar import firing_log
from scar.firing_log import (CANDIDATE_KIND, append_candidate_activity, append_record,
                             candidate_activity_path, read_candidate_activity,
                             read_firing_log_records)
from scar.hooks import hook_failures_path


def _row(**extra):
    return {"ts": "2026-12-18T10:00:00", "repo": "/r", "target": "/r/a.py", **extra}


def test_append_record_writes_one_json_line_and_creates_the_parent(tmp_path):
    path = tmp_path / "deep" / "log.jsonl"
    append_record(path, {"a": 1})
    append_record(path, {"b": 2})
    assert path.read_text().splitlines() == ['{"a": 1}', '{"b": 2}']


def test_candidate_activity_path_is_state_dir_plus_the_file_name(tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "X"))
    assert candidate_activity_path() == tmp_path / "X" / "candidate-activity.jsonl"


def test_append_candidate_activity_stamps_kind_and_lands_in_the_state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "X"))
    assert append_candidate_activity(_row()) is True
    path = tmp_path / "X" / "candidate-activity.jsonl"
    (rec,) = [json.loads(x) for x in path.read_text().splitlines()]
    assert rec["kind"] == CANDIDATE_KIND == "candidate"
    assert rec["target"] == "/r/a.py"
    assert not (tmp_path / "X" / "firing-log.jsonl").exists()


def test_append_candidate_activity_follows_a_state_dir_that_moves(tmp_path, monkeypatch):
    for name in ("A", "B"):
        monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / name))
        append_candidate_activity(_row())
    assert (tmp_path / "A" / "candidate-activity.jsonl").exists()
    assert (tmp_path / "B" / "candidate-activity.jsonl").exists()


def test_append_candidate_activity_has_no_path_parameter():
    import inspect
    assert list(inspect.signature(append_candidate_activity).parameters) == ["record"]


def test_append_candidate_activity_raises_on_io_failure_like_the_firing_log_writers(
        tmp_path, monkeypatch):
    """The caller owns fail-open handling (append_record's contract); this
    module records nothing and imports nothing from hooks."""
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("SCAR_STATE_DIR", str(blocker / "sub"))
    with pytest.raises(OSError):
        append_candidate_activity(_row())
    assert not hook_failures_path().exists()


def test_no_state_writes_and_creates_nothing(tmp_path, monkeypatch):
    from scar import state
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    monkeypatch.setattr(firing_log, "state_dir", lambda: state.NO_STATE)
    assert candidate_activity_path() == state.NO_STATE / "candidate-activity.jsonl"
    assert append_candidate_activity(_row()) is False
    assert list(home.iterdir()) == []
    assert not (home / ".claude").exists()
    assert not (home / ".scar").exists()


def test_read_candidate_activity_keeps_only_kind_candidate(tmp_path):
    path = tmp_path / "c.jsonl"
    lines = [json.dumps({"kind": "candidate", "n": 1}),
             json.dumps({"n": 2}),                      # missing kind: not a row
             json.dumps({"kind": "other", "n": 3}),
             "not json", "[]", "null", "",
             json.dumps({"kind": "candidate", "n": 4})]
    path.write_text("\n".join(lines) + "\n")
    assert [r["n"] for r in read_candidate_activity(path)] == [1, 4]


def test_read_candidate_activity_on_missing_file_is_empty(tmp_path):
    assert read_candidate_activity(tmp_path / "nope.jsonl") == []


def test_read_firing_log_records_drops_candidate_rows(tmp_path):
    path = tmp_path / "f.jsonl"
    path.write_text("\n".join([json.dumps({"scar_ids": [1]}),
                               json.dumps({"kind": "candidate", "x": 1}),
                               json.dumps({"scar_ids": [2]})]) + "\n")
    assert [r["scar_ids"] for r in read_firing_log_records(path)] == [[1], [2]]


def test_tail_still_counts_lines_not_kept_rows(tmp_path):
    path = tmp_path / "f.jsonl"
    path.write_text("\n".join([json.dumps({"scar_ids": [1]}),
                               json.dumps({"kind": "candidate"}),
                               json.dumps({"scar_ids": [3]})]) + "\n")
    assert [r["scar_ids"] for r in read_firing_log_records(path, tail=2)] == [[3]]


def test_module_exports():
    assert {"append_record", "append_candidate_activity", "read_candidate_activity",
            "candidate_activity_path", "CANDIDATE_KIND"} <= set(firing_log.__all__)


def test_firing_log_does_not_import_hooks():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(firing_log.__file__).read_text(encoding="utf-8"))
    imported = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    imported += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not [m for m in imported if "hooks" in m]


# ---------------------------------------------------------------------------
# Path follows the state link (R5)
# ---------------------------------------------------------------------------


def test_candidate_activity_path_follows_the_state_link(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    assert append_candidate_activity(_row()) is True
    legacy = home / ".claude" / "scar-state" / "candidate-activity.jsonl"
    assert legacy.exists()
    # readable through the ~/.scar/state name
    assert (home / ".scar" / "state" / "candidate-activity.jsonl").read_text() == \
        legacy.read_text()


# ---------------------------------------------------------------------------
# Config key (R9)
# ---------------------------------------------------------------------------


def _cfg(tmp_path, body):
    from scar import config
    (tmp_path / "config.json").write_text(body)
    return config.load(tmp_path)


def test_candidate_review_after_matches_defaults_to_ten(tmp_path):
    from scar import config
    assert config.load(tmp_path).candidate_review_after_matches == 10
    assert _cfg(tmp_path, "{}").candidate_review_after_matches == 10


def test_candidate_review_after_matches_reads_a_whole_number_and_zero(tmp_path):
    assert _cfg(tmp_path, '{"candidate_review_after_matches": 3}'
                ).candidate_review_after_matches == 3
    assert _cfg(tmp_path, '{"candidate_review_after_matches": 0}'
                ).candidate_review_after_matches == 0


@pytest.mark.parametrize("bad", ["true", "false", "-1", "2.5", '"10"', "null", "[]"])
def test_an_invalid_candidate_review_after_matches_never_fails_load(tmp_path, bad):
    """A preference key must not take signing down with it: the value is null
    (not the default, a missing key is not a value) and the problem is data."""
    cfg = _cfg(tmp_path, '{"candidate_review_after_matches": %s}' % bad)
    assert cfg.candidate_review_after_matches is None
    (problem,) = cfg.problems
    assert "candidate_review_after_matches" in problem and "config.json" in problem


def test_a_valid_config_has_no_problems(tmp_path):
    from scar import config
    assert config.load(tmp_path).problems == ()
    assert _cfg(tmp_path, '{"candidate_review_after_matches": 4}').problems == ()


def test_signing_keys_still_raise_exactly_as_before(tmp_path):
    from scar.config import ConfigError
    for body in ('{"org": ""}', '{"signed_from": true}', '{"pre_signing": []}',
                 '{"org": "x", "candidate_review_after_matches": "x", "signed_from": 0}'):
        with pytest.raises(ConfigError):
            _cfg(tmp_path, body)


def test_a_sibling_or_pre_rename_key_is_ignored_with_no_alias(tmp_path):
    assert _cfg(tmp_path, '{"review_after_firings": 7}').candidate_review_after_matches == 10
    assert _cfg(tmp_path, '{"candidate_review_after_firings": 3}'
                ).candidate_review_after_matches == 10


# ---------------------------------------------------------------------------
# shadow_candidates (R1, R3)
# ---------------------------------------------------------------------------


def _store(tmp_path):
    from scar.store import ScarStore, init_scars
    init_scars(tmp_path)
    store = ScarStore(tmp_path, tmp_path / ".scars")
    store.ensure_candidates_dir()
    return store


def _cand(store, name, *, status="candidate", anchors="  - path: src/x.py\n", extra=""):
    text = ("---\ntype: fence\ntitle: T\nseverity: low\nconfidence: 0.5\n"
            "created: 2026-12-18\nauthors: [claude-code]\n"
            f"anchors:\n{anchors}{extra}status: {status}\n---\n\nBody.\n")
    (store.candidates_dir / name).write_text(text)


def test_shadow_candidates_keeps_a_plain_candidate(tmp_path):
    store = _store(tmp_path)
    _cand(store, "a.md")
    assert [p.name for p, _ in store.shadow_candidates()] == ["a.md"]


def test_shadow_candidates_excludes_amendments_archived_unparseable(tmp_path):
    store = _store(tmp_path)
    _cand(store, "ok.md")
    _cand(store, "amend.md", status="amendment", extra="amends: 1\n")
    _cand(store, "arch.md", status="archived")
    (store.candidates_dir / "junk.md").write_text("no frontmatter")
    assert [p.name for p, _ in store.shadow_candidates()] == ["ok.md"]


def test_shadow_candidates_excludes_a_blocked_candidate(tmp_path):
    store = _store(tmp_path)
    _cand(store, "ok.md")
    _cand(store, "blocked.md", anchors="  - path:\n")
    names = [p.name for p, _ in store.shadow_candidates()]
    assert "blocked.md" not in names and "ok.md" in names


def test_shadow_candidates_leaves_pattern_vetting_to_the_matcher(tmp_path):
    """The store filters by lifecycle only. Whether a pattern may run is the
    matcher's question (match.runnable_scar), so a bad pattern is still listed."""
    store = _store(tmp_path)
    _cand(store, "redos.md", anchors="  - pattern: '(a+)+$'\n")
    assert [p.name for p, _ in store.shadow_candidates()] == ["redos.md"]


# ---------------------------------------------------------------------------
# Matcher-side shadow path: an unvetted regex never reaches search() (R3)
# ---------------------------------------------------------------------------


def _load(store, name):
    return next((p, s) for p, s in store.shadow_candidates() if p.name == name)


@pytest.mark.parametrize("anchors", [
    "  - pattern: '(a+)+$'\n",
    "  - pattern: '('\n",
    "  - path: src/x.py\n  - pattern: '(a+)+$'\n",
    "  - path: src/x.py\n  - command: '(a+)+$'\n",
    "  - command: '('\n",
])
def test_runnable_scar_refuses_uncompilable_and_redos_anchors(tmp_path, anchors):
    from scar.match import runnable_scar
    store = _store(tmp_path)
    _cand(store, "c.md", anchors=anchors)
    assert runnable_scar(_load(store, "c.md")[1]) is False


@pytest.mark.parametrize("anchors", [
    "  - pattern: 'foo+'\n", "  - path: src/x.py\n", "  - command: 'git push'\n"])
def test_runnable_scar_accepts_plain_anchors(tmp_path, anchors):
    from scar.match import runnable_scar
    store = _store(tmp_path)
    _cand(store, "c.md", anchors=anchors)
    assert runnable_scar(_load(store, "c.md")[1]) is True


def test_shadow_matchers_never_search_an_unrunnable_pattern(tmp_path, monkeypatch):
    from scar import match
    store = _store(tmp_path)
    _cand(store, "redos.md", anchors="  - pattern: '(a+)+$'\n  - command: '(b+)+$'\n")
    _cand(store, "ok.md", anchors="  - path: src/x.py\n")
    shadow = store.shadow_candidates()

    def boom(pattern, text, limit=match.MAX_ANCHOR_SCAN):
        raise AssertionError(f"search() reached for {pattern!r}")
    monkeypatch.setattr(match, "_pattern_anchor_matches", boom)
    hits = match.shadow_match_target(shadow, tmp_path, "src/x.py", "a" * 40 + "!")
    assert [m.source.name for m in hits] == ["ok.md"]
    assert match.shadow_match_command(store, "b" * 40 + "!", shadow) == []


def test_shadow_match_target_uses_the_active_matcher(tmp_path):
    """Same matcher: an identical active scar and candidate match the same."""
    from scar import match
    store = _store(tmp_path)
    _cand(store, "c.md", anchors="  - path: src/\n  - pattern: 'TODO'\n")
    cand = store.shadow_candidates()
    for rel, content in (("src/x.py", "TODO"), ("src/x.py", ""), ("docs/a.md", "TODO")):
        assert [m.matched_by for m in match.shadow_match_target(cand, tmp_path, rel, content)] \
            == [m.matched_by for m in match._match_target(cand, tmp_path, rel, content)]


def test_shadow_candidates_on_a_store_with_no_candidates_dir(tmp_path):
    from scar.store import ScarStore
    (tmp_path / ".scars").mkdir()
    assert ScarStore(tmp_path, tmp_path / ".scars").shadow_candidates() == []


# ---------------------------------------------------------------------------
# anchor_fingerprint
# ---------------------------------------------------------------------------


def _scar(**kw):
    from scar.model import Scar
    return Scar(**kw)


def test_anchor_fingerprint_is_twelve_hex_and_stable():
    from scar.match import anchor_fingerprint
    fp = anchor_fingerprint(_scar(path_anchors=["src/x.py"]))
    assert len(fp) == 12 and int(fp, 16) >= 0
    assert fp == anchor_fingerprint(_scar(path_anchors=["src/x.py"], title="other"))


def test_anchor_fingerprint_changes_with_anchors_not_their_order():
    from scar.match import anchor_fingerprint
    a = anchor_fingerprint(_scar(path_anchors=["a", "b"]))
    assert a == anchor_fingerprint(_scar(path_anchors=["b", "a"]))
    assert a != anchor_fingerprint(_scar(path_anchors=["a"]))
    assert a != anchor_fingerprint(_scar(pattern_anchors=["a", "b"]))
    assert anchor_fingerprint(_scar(command_anchors=["git push"])) != \
        anchor_fingerprint(_scar(symbol_anchors=["git push"]))
