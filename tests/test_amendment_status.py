"""Amendment files own a status (#528): an older CLI refuses them.

`status: amendment` is the one discriminator. Scar 0.39.0 promotes only
`status: candidate`, so a stale local CLI fails closed instead of promoting an
amendment as a duplicate scar. Each test was red first.
"""

import json

import pytest

from scar.cli import main
from scar.lint import lint_text
from scar.model import (LIFECYCLE, LIFECYCLE_TRANSITIONS, PROMOTE_ONLY, STATUSES,
                        parse_scar_text, policy)
from scar.store import _check_transition

from test_amendment import amendable_hash, cands, run, snapshot
from test_amendment import world as amend_world  # noqa: F401  (fixture)


@pytest.fixture
def world(request):
    return request.getfixturevalue("amend_world")


# -- the table ---------------------------------------------------------------

def test_amendment_is_a_status_whose_only_move_is_archived():
    assert "amendment" in STATUSES
    p = policy("amendment")
    assert p.moves == ("archived",)
    assert not (p.fires or p.signable or p.act_judged)
    assert LIFECYCLE_TRANSITIONS["amendment"] == ("archived",)


def test_an_amendment_never_becomes_active():
    assert "active" not in LIFECYCLE["amendment"].moves
    assert not any(n == "amendment" for p in LIFECYCLE.values() for n in p.moves)
    for via in (False, True):
        with pytest.raises(ValueError):
            _check_transition("amendment", "active", via_promote=via)
    assert ("candidate", "active") in PROMOTE_ONLY


# -- the one rule: the status is the discriminator -----------------------------

def _text(status, keys):
    return ("---\n" + keys + "type: deadend\ntitle: T\nseverity: medium\nconfidence: 0.7\n"
            'created: 2026-06-11\nauthors: ["claude-code"]\nanchors:\n  - path: src/\n'
            f"status: {status}\n---\n\nbody\n")


def test_is_amendment_is_the_status_alone():
    a = parse_scar_text(_text("amendment", ""))
    assert a.is_amendment and not a.has_amendment_keys
    c = parse_scar_text(_text("candidate", "amends: 3\n"))
    assert not c.is_amendment and c.has_amendment_keys
    h = parse_scar_text(_text("archived", "amends: 3\namends_base: u\n"))
    assert not h.is_amendment and h.has_amendment_keys
    assert parse_scar_text(_text("candidate", "amends: abc\n")).has_amendment_keys
    assert not parse_scar_text(_text("candidate", "")).has_amendment_keys


def _errors(text):
    return [f.message for f in lint_text(text) if f.level == "error"]


def test_an_amendment_without_amends_is_a_lint_error():
    errs = _errors(_text("amendment", ""))
    assert any("amends" in m and "status: amendment" in m for m in errs), errs


@pytest.mark.parametrize("keys", ["amends: 3\n", "amends_base: " + "u" + "A" * 46 + "\n",
                                  "amends: abc\n", "amends: 3\namends: 4\n"])
def test_a_candidate_carrying_amendment_keys_is_an_error_naming_the_status(keys):
    errs = _errors(_text("candidate", keys))
    assert any("status: amendment" in m for m in errs), errs


def test_an_archived_amendment_keeps_its_keys_without_error():
    base = "u" + "A" * 46
    assert _errors(_text("archived", f"amends: 3\namends_base: {base}\n")) == []


def test_an_amendment_status_is_pending_for_the_candidate_warnings():
    text = _text("amendment", "amends: 3\n").replace(
        "authors:", "promoted_by: mara\nauthors:", 1)
    assert any("promoted_by" in f.message for f in lint_text(text) if f.level == "warning")


# -- promote fails closed ---------------------------------------------------------

def test_amend_writes_status_amendment(world, monkeypatch):
    store, *_ = world
    assert run(store, monkeypatch, "amend", "3") == 0
    (name,) = cands(store)
    text = (store.candidates_dir / name).read_text()
    assert "\nstatus: amendment\n" in text and "status: candidate" not in text
    assert parse_scar_text(text).is_amendment


def test_promote_refuses_a_candidate_with_amends_keys(world, monkeypatch, capsys):
    store, target, base, put = world
    cand = put(status="candidate")
    before = snapshot(store)
    with pytest.raises(ValueError, match="status: amendment"):
        store.check_promotable(cand)
    with pytest.raises(ValueError):
        store.promote(cand, reviewer="k")
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k", "--yes") == 1
    assert "status: amendment" in capsys.readouterr().out
    assert snapshot(store) == before


def test_promote_refuses_an_amendment_without_amends(world, monkeypatch):
    store, _, _, put = world
    cand = put(text=_text("amendment", ""))
    before = snapshot(store)
    with pytest.raises(ValueError):
        store.check_promotable(cand)
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k", "--yes") == 1
    assert snapshot(store) == before


def test_an_amendment_is_never_promoted_as_a_new_scar(world):
    store, _, _, put = world
    cand = put()
    before = snapshot(store)
    with pytest.raises(ValueError, match="amendment"):
        store.prepare_promotion(cand, reviewer="k")
    assert snapshot(store) == before


def test_a_promoted_amendment_leaves_the_targets_status(world, monkeypatch):
    store, target, base, put = world
    text = target.read_text().replace("status: active", "status: challenged")
    target.write_text(text)
    base = amendable_hash(parse_scar_text(text))
    cand = put(base=base)
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k", "--yes") == 0
    assert not cand.exists()
    assert parse_scar_text(target.read_text()).status == "challenged"


def test_archive_retires_an_amendment_and_keeps_its_history(world, monkeypatch, capsys):
    store, target, base, put = world
    cand = put()
    assert run(store, monkeypatch, "archive", cand.name, "--reason", "no") == 0
    kept = parse_scar_text(cand.read_text())
    assert kept.status == "archived" and kept.amends == 3
    capsys.readouterr()
    assert run(store, monkeypatch, "lint", "--json") == 0
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k", "--yes") == 1


def test_a_pending_amendment_blocks_a_second_draft_only_while_pending(world, monkeypatch):
    store, target, base, put = world
    cand = put()
    assert run(store, monkeypatch, "amend", "3") == 1
    assert run(store, monkeypatch, "archive", cand.name, "--reason", "no") == 0
    assert run(store, monkeypatch, "amend", "3") == 0


# -- every surface that lists or counts candidates -----------------------------------
# Choice: an amendment is awaiting the same `scar promote`, so it stays IN the
# `candidates` list and count; additive keys name which of them amend a scar.

def test_pending_amendments_is_the_amendment_subset_of_pending_candidates(world):
    store, _, _, put = world
    amend = put()
    plain = store.candidates_dir / "plain.md"
    plain.write_text(_text("candidate", ""))
    assert [p.name for p in store.pending_candidates()] == [amend.name, "plain.md"]
    assert [p.name for p in store.pending_amendments()] == [amend.name]


def test_status_json_lists_amendments_additively(world, monkeypatch, capsys):
    store, _, _, put = world
    put()
    capsys.readouterr()
    assert run(store, monkeypatch, "status", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert "amend-3-tried-x.md" in data["candidates"]
    assert data["amendments"] == ["amend-3-tried-x.md"]
    assert data["counts"]["candidates"] == 1 and data["counts"]["amendments"] == 1


def test_status_plain_says_how_many_are_amendments(world, monkeypatch, capsys):
    store, _, _, put = world
    put()
    capsys.readouterr()
    assert run(store, monkeypatch, "status") == 0
    out = capsys.readouterr().out
    assert "1 candidate(s) pending review (1 amending an active scar)" in out
    assert "amendment: amend-3-tried-x.md" in out


def test_gc_marks_which_pending_files_are_amendments(world):
    from scar import gc as gc_mod
    store, _, _, put = world
    put()
    (store.candidates_dir / "plain.md").write_text(_text("candidate", ""))
    rows = {r["name"]: r for r in gc_mod.candidate_ages(store)}
    assert rows["amend-3-tried-x.md"]["amendment"] is True
    assert rows["plain.md"]["amendment"] is False


def test_session_notice_counts_amendments(world, monkeypatch, capsys):
    store, _, _, put = world
    put()
    monkeypatch.chdir(store.root)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps({"cwd": str(store.root)})))
    capsys.readouterr()
    assert main(["hook", "session-notice"]) == 0
    ctx = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "1 candidate(s) pending review (1 amending an active scar)" in ctx


def test_an_amendment_never_fires_and_is_never_returned_by_check_or_mcp(world, monkeypatch, capsys):
    from scar.mcp import _handle
    store, _, _, put = world
    put()
    capsys.readouterr()
    assert run(store, monkeypatch, "check", "src/x.py", "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert "amend-3" not in json.dumps(data)
    out = _handle("tools/call", {"name": "scar_why",
                                 "arguments": {"repo": str(store.root), "path": "src/x.py"}})
    assert "amend-3" not in json.dumps(out)
    assert "Tried X, failed harder" not in json.dumps(out)


def test_lint_json_lists_a_status_amendment_under_amendments(world, monkeypatch, capsys):
    store, _, _, put = world
    put()
    capsys.readouterr()
    assert run(store, monkeypatch, "lint", "--json") == 0
    rows = json.loads(capsys.readouterr().out)["amendments"]
    assert [r["candidate"] for r in rows] == [".scars/candidates/amend-3-tried-x.md"]


def test_lint_json_does_not_judge_a_candidate_with_keys_as_an_amendment(world, monkeypatch, capsys):
    store, _, _, put = world
    put(status="candidate")
    capsys.readouterr()
    assert run(store, monkeypatch, "lint", "--json") == 1
    data = json.loads(capsys.readouterr().out)
    assert data["amendments"] == []
    assert ".scars/candidates/amend-3-tried-x.md" in data["failed_files"]
