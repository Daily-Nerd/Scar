"""Promoting an amendment under an org (#528): signed in the same step.

Runs against the strict fake signer and checker of test_resign; the real
programs are never run. Every refusal that needs no person is made before the
first touch, a cancelled touch or a lost race writes nothing, and a signed
amendment leaves a scar whose act matches its record.
"""
import json
import os

import pytest

from scar import cli, hosts, presence
from scar.cli import main
from scar.model import parse_scar_text
from scar.record import amendable_hash, record_hash

from test_amendment import amendment_text
from test_resign import RECEIPT, make_act, put, scar_text
from test_resign import fakes as resign_fakes  # noqa: F401  (fixture)
from test_resign import repo as resign_repo  # noqa: F401  (fixture)


@pytest.fixture
def repo(request):
    return request.getfixturevalue("resign_repo")


@pytest.fixture
def fakes(request):
    return request.getfixturevalue("resign_fakes")


def signed_target(repo, status="active"):
    act = make_act(record_hash(parse_scar_text(scar_text(status=status))))
    return put(repo, scar_text(act=f"promotion_act: {act}\npromotion_receipt: {RECEIPT}\n",
                               status=status))


def draft(repo, target, name="amend-1-tried-x.md", **kw):
    base = amendable_hash(parse_scar_text(target.read_text()))
    p = repo / ".scars" / "candidates" / name
    p.write_text(amendment_text(base, amends="1", **kw))
    return p


def new_candidate(repo, name="new-one.md"):
    p = repo / ".scars" / "candidates" / name
    p.write_text("---\ntype: deadend\ntitle: Tried 9, failed\nseverity: medium\n"
                 'confidence: 0.7\ncreated: 2026-06-10\nauthors: ["claude-code"]\n'
                 "anchors:\n  - path: src/\nevidence:\n  - commit: abc1234\n"
                 "status: candidate\n---\n\nWhy 9 failed.\n")
    return p


def tty(monkeypatch, answers=()):
    monkeypatch.setattr(cli, "_stdin_is_a_terminal", lambda: True)
    asked, queue = [], list(answers)

    def ask(question):
        asked.append(question)
        return queue.pop(0) if queue else False
    monkeypatch.setattr(hosts, "ask_yes_no", ask)
    return asked


def snapshot(repo):
    return {p: p.read_bytes() for p in (repo / ".scars").rglob("*") if p.is_file()}


def act_matches(path):
    scar = parse_scar_text(path.read_text())
    return presence.act_inputs_hash(scar.promotion_act) == record_hash(scar)


def promote(*names):
    return main(["promote", *names, "--reviewer", "k"])


# -- 4.1 signed in the same step ---------------------------------------------


def test_signed_amend_act_matches_and_lint_clean(repo, fakes, monkeypatch, capsys):
    signer, _ = fakes
    target = signed_target(repo)
    cand = draft(repo, target)
    asked = tty(monkeypatch, [True])
    assert promote(cand.name) == 0
    scar = parse_scar_text(target.read_text())
    assert scar.title == "Tried X, failed harder" and scar.promotion_receipt == RECEIPT
    assert act_matches(target) and not cand.exists()
    assert len(signer.calls("sign")) == 1 and len(asked) == 1
    out = capsys.readouterr().out
    assert "amended scar 1" in out and "(signed)" in out
    assert main(["lint"]) == 0, capsys.readouterr().out


def test_org_unsigned_target_becomes_signed_not_pin_stale(repo, fakes, monkeypatch, capsys):
    (repo / ".scars" / "config.json").write_text(json.dumps({"org": cli_org(), "signed_from": 2}))
    target = put(repo, scar_text())  # no act: pre-signing, pinned
    cand = draft(repo, target)
    tty(monkeypatch, [True])
    assert promote(cand.name) == 0
    assert act_matches(target)
    capsys.readouterr()
    assert main(["lint"]) == 0, capsys.readouterr().out


def cli_org():
    from test_resign import ORG
    return ORG


@pytest.mark.parametrize("status", ["challenged"])
def test_org_challenged_no_touch(repo, fakes, monkeypatch, capsys, status):
    signer, _ = fakes
    target = signed_target(repo, status=status)
    cand = draft(repo, target)
    tty(monkeypatch, [True])
    before = snapshot(repo)
    assert promote(cand.name) == 1
    assert signer.calls("sign") == [] and snapshot(repo) == before
    assert "only an active scar is signed" in capsys.readouterr().out


def test_org_orphaned_no_touch(repo, fakes, monkeypatch):
    signer, _ = fakes
    target = signed_target(repo, status="orphaned")
    cand = draft(repo, target)
    tty(monkeypatch, [True])
    before = snapshot(repo)
    assert promote(cand.name) == 1
    assert signer.calls("sign") == [] and snapshot(repo) == before


def test_org_decline_touch_count_0(repo, fakes, monkeypatch):
    signer, _ = fakes
    target = signed_target(repo)
    cand = draft(repo, target)
    asked = tty(monkeypatch, [False])
    before = snapshot(repo)
    assert promote(cand.name) == 1
    assert asked == ["amend scar 1 as shown?"]
    assert signer.calls("sign") == [] and snapshot(repo) == before


def test_no_org_no_signer_call(repo, fakes, monkeypatch):
    signer, _ = fakes
    (repo / ".scars" / "config.json").write_text(json.dumps({}))
    target = put(repo, scar_text())
    cand = draft(repo, target)
    tty(monkeypatch, [True])
    assert promote(cand.name) == 0
    assert signer.calls() == [] and "promotion_act" not in target.read_text()


def test_preflight_refuses_amendment_before_touching_earlier_new_scars(
        repo, fakes, monkeypatch, capsys):
    signer, _ = fakes
    target = signed_target(repo, status="challenged")
    new = new_candidate(repo)
    cand = draft(repo, target)
    tty(monkeypatch, [True])
    before = snapshot(repo)
    assert promote(new.name, cand.name) == 1
    assert signer.calls("sign") == [] and snapshot(repo) == before
    assert "only an active scar is signed" in capsys.readouterr().out


# -- 4.2 cancel and race -------------------------------------------------------


def test_cancelled_touch_both_files_identical(repo, fakes, monkeypatch, capsys):
    signer, checker = fakes
    signer.reply("sign", ({"error": "user_cancel"}, 1))
    target = signed_target(repo)
    cand = draft(repo, target)
    tty(monkeypatch, [True])
    before = snapshot(repo)
    assert promote(cand.name) == 1
    assert snapshot(repo) == before and checker.calls("check-act") == []
    assert "cancelled" in capsys.readouterr().out


def test_target_mutated_during_touch_refused_both_intact(repo, fakes, monkeypatch, capsys):
    target = signed_target(repo)
    cand = draft(repo, target)
    cand_before = cand.read_bytes()
    real_sign = presence.sign

    def sign_then_race(*args):
        result = real_sign(*args)
        target.write_text(target.read_text() + "\nA line added during the touch.\n")
        return result
    monkeypatch.setattr(presence, "sign", sign_then_race)
    tty(monkeypatch, [True])
    assert promote(cand.name) == 1
    assert "A line added during the touch." in target.read_text()
    assert parse_scar_text(target.read_text()).title == "Tried X, failed"
    assert cand.read_bytes() == cand_before
    out = capsys.readouterr().out
    assert "changed while it was being signed" in out and "touch was spent" in out


def test_refusal_reports_reason_and_touch_spent(repo, fakes, monkeypatch, capsys):
    _, checker = fakes
    checker.reply("check-act", ({"reason": "bad", "valid": False}, 1))
    target = signed_target(repo)
    cand = draft(repo, target)
    before = snapshot(repo)
    tty(monkeypatch, [True])
    assert promote(cand.name) == 1
    assert snapshot(repo) == before
    assert "the touch was spent" in capsys.readouterr().out


# -- 4.3 content-only guarantee, signed ----------------------------------------


def test_content_only_guarantee_signed(repo, fakes, monkeypatch):
    target = signed_target(repo)
    cand = draft(repo, target)
    old = parse_scar_text(target.read_text())
    tty(monkeypatch, [True])
    assert promote(cand.name) == 0
    new = parse_scar_text(target.read_text())
    for name in ("id", "type", "status", "created", "authors", "promoted_by",
                 "promoted_by_source", "promoted_from"):
        assert getattr(new, name) == getattr(old, name), name
    assert [e for e in new.evidence[:len(old.evidence)]] == old.evidence
    assert len(new.evidence) == len(old.evidence) + 1
    assert new.evidence[-1].startswith("note: amended ") or "amended" in str(new.evidence[-1])
    assert new.promotion_act != old.promotion_act and new.promotion_receipt == RECEIPT
    assert target.name == "0001-tried-x.deadend.md"


def test_signed_amendment_with_a_leftover_candidate_is_reported_as_written(
        repo, fakes, monkeypatch, capsys):
    target = signed_target(repo)
    cand = draft(repo, target)
    other = new_candidate(repo)
    tty(monkeypatch, [True, True])
    cand.parent.chmod(0o500)
    try:
        if os.access(cand.parent, os.W_OK):
            pytest.skip("directory permissions are not enforced here")
        assert promote(cand.name, other.name) == 1
        out = capsys.readouterr().out
    finally:
        cand.parent.chmod(0o755)
    assert "harder" in target.read_text() and act_matches(target)
    assert "amended scar 1" in out and "not removed" in out
    assert f"rm .scars/candidates/{cand.name}" in out
    assert "promoted 1 of 2" in out and "promoted 0 of 2" not in out
