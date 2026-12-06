"""The downgrade guard (#392): `scar lint` is structural, runs in CI with no
verifier, and refuses the way signing could be switched off by editing files.

The attack is not forging an act (the checker catches that); it is deleting the
org from the config so promote stops asking for one, or dropping an act from a
scar. Both are structural facts a lint can see.
"""
import base64
from scar.actor import Actor
import json
import subprocess

import pytest

from scar import config
from scar.cli import main
from scar.model import parse_scar_text
from scar.record import record_hash
from scar.store import ScarStore, init_scars

ORG = "uEiARDVf_JDy-0rOjSM1lEH6YMSEdD2RQiuviL-AsSVLq4A"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    init_scars(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def make_act(inputs_hash):
    """A compact JWS shape with a real payload and a junk signature. Scar only
    decodes the payload here; whether the signature is genuine is the checker's job."""
    payload = base64.urlsafe_b64encode(
        json.dumps({"inputs_hash": inputs_hash}).encode()).rstrip(b"=").decode()
    return f"h.{payload}.s"


def scar(repo, n, act=True, status="active", name=None, act_value=None):
    lines = [f"id: {n}", "type: fence", f"title: Scar {n}", "severity: low", "confidence: 0.5",
             "created: 2026-11-01", 'authors: ["claude-code"]', "promoted_by: kibukx"]
    tail = ["anchors:", "  - path: src/x.py", f"status: {status}"]
    p = repo / ".scars" / (name or f"{n:04d}-s{n}.fence.md")

    def write(extra):
        p.write_text("---\n" + "\n".join(lines + extra + tail) + "\n---\n\nBody.\n")

    write([])
    if act:
        # The act signs the record, so it carries the hash of this very file.
        act_text = act_value if act_value is not None else make_act(
            record_hash(parse_scar_text(p.read_text())))
        write([f"promotion_act: {act_text}", f"promotion_receipt: uEiR{n}"])
    return p


def cfg(repo, **kw):
    (repo / ".scars" / "config.json").write_text(json.dumps(kw))


def lint(capsys):
    rc = main(["lint"])
    return rc, capsys.readouterr().out


def test_without_an_org_and_without_acts_nothing_changes(repo, capsys):
    scar(repo, 1, act=False)
    rc, _ = lint(capsys)
    assert rc == 0


def test_an_act_with_no_config_is_an_error(repo, capsys):
    scar(repo, 1)
    rc, out = lint(capsys)
    assert rc == 1
    assert "promotion_act" in out and "no org" in out


def test_deleting_the_org_while_acts_remain_is_an_error(repo, capsys):
    scar(repo, 1)
    cfg(repo)  # the org key is gone
    rc, out = lint(capsys)
    assert rc == 1
    assert "promotion_act" in out and "no org" in out


def test_org_and_every_scar_signed_is_clean(repo, capsys):
    scar(repo, 1)
    scar(repo, 2)
    cfg(repo, org=ORG, signed_from=1)
    rc, _ = lint(capsys)
    assert rc == 0


def test_a_scar_promoted_under_the_org_without_an_act_is_an_error(repo, capsys):
    scar(repo, 1)
    scar(repo, 2, act=False)
    cfg(repo, org=ORG, signed_from=1)
    rc, out = lint(capsys)
    assert rc == 1
    assert "0002-s2.fence.md" in out and "promotion_act" in out


@pytest.mark.parametrize("status", ["orphaned", "challenged"])
def test_the_guard_covers_every_status_a_command_can_sign_again(repo, capsys, status):
    scar(repo, 1, act=False, status=status)
    cfg(repo, org=ORG, signed_from=1)
    rc, out = lint(capsys)
    assert rc == 1 and "promotion_act" in out


def test_the_guard_skips_an_archived_scar(repo, capsys):
    """#442: archived is terminal and nothing can sign it, so a missing act
    there is an error no command could clear. It never fires, so the act
    protects nothing; its receipt still reaches the first-acceptance check."""
    scar(repo, 1, act=False, status="archived")
    cfg(repo, org=ORG, signed_from=1)
    rc, out = lint(capsys)
    assert rc == 0 and "promotion_act" not in out


def test_an_id_below_signed_from_alone_does_not_excuse_a_missing_act(repo, capsys):
    """#513: the id is chosen by whoever writes the file, so it cannot say the
    scar predates the org. Only a pin in the reviewed config can."""
    scar(repo, 1, act=False)
    scar(repo, 2, act=False)
    scar(repo, 3)
    cfg(repo, org=ORG, signed_from=3)
    rc, out = lint(capsys)
    assert rc == 1
    assert "0001-s1.fence.md: error" in out and "0002-s2.fence.md: error" in out


def test_an_org_with_no_signed_from_is_an_error_that_names_the_fix(repo, capsys):
    scar(repo, 1, act=False)
    cfg(repo, org=ORG)
    rc, out = lint(capsys)
    assert rc == 1
    assert "signed_from" in out and "next id is 2" in out


def test_signed_from_beyond_the_next_id_would_let_unsigned_scars_through(repo, capsys):
    scar(repo, 1, act=False)
    cfg(repo, org=ORG, signed_from=50)
    rc, out = lint(capsys)
    assert rc == 1
    assert "signed_from" in out and "50" in out


def test_signed_from_at_the_next_id_is_the_normal_state_of_a_new_org(repo, capsys):
    p = scar(repo, 1, act=False)
    cfg(repo, org=ORG, signed_from=2, pre_signing={"1": pin(p)})
    rc, _ = lint(capsys)
    assert rc == 0


def test_candidates_are_outside_the_guard(repo, capsys):
    cfg(repo, org=ORG, signed_from=1)
    (repo / ".scars" / "candidates" / "c.md").write_text(
        "---\ntype: fence\ntitle: C\nseverity: low\nconfidence: 0.5\ncreated: 2026-11-01\n"
        'authors: ["claude-code"]\nanchors:\n  - path: src/x.py\nstatus: candidate\n---\n\nBody.\n')
    rc, _ = lint(capsys)
    assert rc == 0


@pytest.mark.parametrize("content", ["{bad", "[]", '{"org": ""}', '{"org": 5}',
                                     '{"org": "o", "signed_from": 0}',
                                     '{"org": "o", "signed_from": "3"}',
                                     '{"org": "o", "signed_from": true}',
                                     '{"org": "o", "signed_from": 1.5}'])
def test_a_config_that_cannot_be_read_is_an_error_not_no_org(repo, capsys, content):
    scar(repo, 1, act=False)
    (repo / ".scars" / "config.json").write_text(content)
    rc, out = lint(capsys)
    assert rc == 1
    assert "config.json" in out


def test_the_guard_needs_no_verifier(repo, capsys, monkeypatch, tmp_path):
    from scar import presence
    monkeypatch.setattr(presence, "CHECKER", str(tmp_path / "absent"))
    monkeypatch.setattr(presence, "SIGNER", str(tmp_path / "absent"))
    scar(repo, 1)
    cfg(repo, org=ORG, signed_from=1)
    rc, _ = lint(capsys)
    assert rc == 0


def test_config_reads_signed_from():
    assert config.Config(org="o", signed_from=3).signed_from == 3


def test_promote_refuses_an_org_without_signed_from_before_any_touch(repo, capsys, tmp_path, monkeypatch):
    from presence_fakes import FakeBinary

    from scar import presence
    signer = FakeBinary(tmp_path, "handsal-sign")
    checker = FakeBinary(tmp_path, "handsal-check")
    monkeypatch.setattr(presence, "SIGNER", str(signer.path))
    monkeypatch.setattr(presence, "CHECKER", str(checker.path))
    cfg(repo, org=ORG)
    cand = repo / ".scars" / "candidates" / "c.md"
    cand.write_text(
        "---\ntype: fence\ntitle: C\nseverity: low\nconfidence: 0.5\ncreated: 2026-11-01\n"
        'authors: ["claude-code"]\nanchors:\n  - path: src/x.py\nstatus: candidate\n---\n\nBody.\n')
    before = cand.read_bytes()
    assert main(["promote", "c.md", "--reviewer", "k"]) == 1
    out = capsys.readouterr().out
    assert "signed_from" in out
    assert signer.calls() == [] and checker.calls() == []
    assert cand.read_bytes() == before
    assert ScarStore.discover(repo).next_id() == 1


# ---- a stale act (#409): the act no longer matches the record it sits on ----


def signed_repo(repo):
    p = scar(repo, 1)
    cfg(repo, org=ORG, signed_from=1)
    return p


def test_an_act_that_matches_its_record_is_clean_and_says_nothing(repo, capsys):
    signed_repo(repo)
    rc, out = lint(capsys)
    assert rc == 0
    assert "signature" not in out and "matches" not in out


def test_a_hand_edited_anchor_makes_the_act_stale(repo, capsys):
    # The anchor writer refuses a signed scar now (#412), so the stale file
    # is made the way it still can be: by editing it by hand.
    p = signed_repo(repo)
    p.write_text(p.read_text().replace("- path: src/x.py", "- path: src/y.py"))
    rc, out = lint(capsys)
    assert rc == 1
    assert "0001-s1.fence.md" in out and "scar 1" in out and "new signature" in out
    assert "promoted_from" in out


@pytest.mark.parametrize("old,new", [("Body.", "Body, edited."),
                                     ("title: Scar 1", "title: Scar one"),
                                     ("severity: low", "severity: high")])
def test_editing_a_signed_field_makes_the_act_stale(repo, capsys, old, new):
    p = signed_repo(repo)
    p.write_text(p.read_text().replace(old, new))
    rc, out = lint(capsys)
    assert rc == 1
    assert "scar 1" in out and "new signature" in out


def test_transition_and_evidence_notes_do_not_stale_the_act(repo, capsys):
    p = signed_repo(repo)
    store = ScarStore.discover(repo)
    store.append_evidence_note(1, "note: seen again", Actor("t", "explicit"))
    store.transition(1, "challenged", "looked odd", "2026-11-02", actor=Actor("t", "explicit"))
    assert "challenged" in p.read_text()
    rc, out = lint(capsys)
    assert rc == 0, out


@pytest.mark.parametrize("act_value", [
    "only.two",                      # not three segments
    "a.b.c.d",                       # too many segments
    "h.!!not-base64!!.s",            # payload is not base64
    "h." + base64.urlsafe_b64encode(b"not json").decode().rstrip("=") + ".s",
    "h." + base64.urlsafe_b64encode(b"[1]").decode().rstrip("=") + ".s",   # not an object
    "h." + base64.urlsafe_b64encode(b"{}").decode().rstrip("=") + ".s",    # no inputs_hash
    "h." + base64.urlsafe_b64encode(b'{"inputs_hash": 5}').decode().rstrip("=") + ".s",
])
def test_an_act_that_cannot_be_read_is_an_error(repo, capsys, act_value):
    scar(repo, 1, act_value=act_value)
    cfg(repo, org=ORG, signed_from=1)
    rc, out = lint(capsys)
    assert rc == 1
    assert "scar 1" in out and "cannot be read" in out


def test_a_scar_with_no_act_gets_no_stale_finding(repo, capsys):
    p = scar(repo, 1, act=False)
    cfg(repo, org=ORG, signed_from=2, pre_signing={"1": pin(p)})
    rc, out = lint(capsys)
    assert rc == 0 and "new signature" not in out


def test_signing_off_reports_one_error_for_a_stale_act_not_two(repo, capsys):
    p = scar(repo, 1)
    p.write_text(p.read_text().replace("Body.", "Edited."))
    rc, out = lint(capsys)  # no org: the act has no org to answer to
    assert rc == 1
    assert "no org" in out and "new signature" not in out


# ---- the pinned pre-signing set (#513): the obligation keys on reviewed config,
# never on a value inside the file being judged ----


def pin(path):
    """The record hash lint compares a pre-signing pin against."""
    return record_hash(parse_scar_text(path.read_text()))


def idless(repo, name="0099-hand.fence.md", status="active"):
    p = repo / ".scars" / name
    p.write_text(
        "---\ntype: fence\ntitle: Hand written\nseverity: low\nconfidence: 0.5\n"
        'created: 2026-11-01\nauthors: ["claude-code"]\npromoted_by: kibukx\n'
        f"anchors:\n  - path: src/x.py\nstatus: {status}\n---\n\nBody.\n")
    return p


def test_a_hand_written_scar_with_a_low_unused_id_needs_an_act(repo, capsys):
    legacy = scar(repo, 1, act=False)
    scar(repo, 3)
    hand = scar(repo, 2, act=False)  # an id nobody used, below signed_from
    cfg(repo, org=ORG, signed_from=3, pre_signing={"1": pin(legacy)})
    rc, out = lint(capsys)
    assert rc == 1
    assert hand.name in out and "carries no promotion_act" in out
    assert "0001-s1.fence.md: error" not in out


def test_a_scar_with_no_id_under_an_org_is_an_error(repo, capsys):
    scar(repo, 1)
    hand = idless(repo)
    cfg(repo, org=ORG, signed_from=1)
    rc, out = lint(capsys)
    assert rc == 1
    assert hand.name in out and "has no id" in out


def test_a_scar_with_no_id_but_an_act_is_still_an_error(repo, capsys):
    scar(repo, 1)
    hand = idless(repo)
    # A record with no id has no hash, so no act could ever match it.
    hand.write_text(hand.read_text().replace(
        "anchors:", f"promotion_act: {make_act('uX')}\nanchors:"))
    cfg(repo, org=ORG, signed_from=1)
    rc, out = lint(capsys)
    assert rc == 1 and "has no id" in out


def test_every_pinned_pre_signing_scar_passes(repo, capsys):
    one = scar(repo, 1, act=False)
    two = scar(repo, 2, act=False, status="challenged")
    scar(repo, 3)
    cfg(repo, org=ORG, signed_from=3, pre_signing={"1": pin(one), "2": pin(two)})
    rc, out = lint(capsys)
    assert rc == 0, out


def test_a_pinned_scar_whose_record_changed_is_an_error(repo, capsys):
    legacy = scar(repo, 1, act=False)
    cfg(repo, org=ORG, signed_from=2, pre_signing={"1": pin(legacy)})
    legacy.write_text(legacy.read_text().replace("Body.", "Body, edited."))
    rc, out = lint(capsys)
    assert rc == 1
    assert "0001-s1.fence.md" in out and "pre_signing" in out
    assert "run scar resign --id 1" in out


def test_an_unpinned_scar_below_signed_from_is_told_the_pin_to_add(repo, capsys):
    legacy = scar(repo, 1, act=False)
    cfg(repo, org=ORG, signed_from=2)
    rc, out = lint(capsys)
    assert rc == 1
    assert "pre_signing" in out and f'"1": "{pin(legacy)}"' in out


def test_an_archived_scar_is_still_skipped_pinned_or_not(repo, capsys):
    scar(repo, 1, act=False, status="archived")
    idless(repo, status="archived")
    cfg(repo, org=ORG, signed_from=2)
    rc, out = lint(capsys)
    assert rc == 0, out


def test_with_no_org_an_unpinned_or_idless_scar_is_unchanged(repo, capsys):
    scar(repo, 1, act=False)
    idless(repo)
    rc, out = lint(capsys)
    assert rc == 0, out


def test_a_pin_at_or_after_signed_from_is_a_config_error(repo, capsys):
    p = scar(repo, 1, act=False)
    scar(repo, 2)
    cfg(repo, org=ORG, signed_from=1, pre_signing={"1": pin(p)})
    rc, out = lint(capsys)
    assert rc == 1
    assert "config.json" in out and "pre_signing" in out and "signed_from" in out


@pytest.mark.parametrize("pins", ['[]', '"x"', '{"0": "u"}', '{"01": "u"}', '{"a": "u"}',
                                  '{"1": 5}', '{"1": ""}', '{"1": "not-a-hash"}'])
def test_a_damaged_pre_signing_is_an_error_not_an_empty_set(repo, capsys, pins):
    scar(repo, 1, act=False)
    (repo / ".scars" / "config.json").write_text(
        '{"org": "o", "signed_from": 2, "pre_signing": ' + pins + '}')
    rc, out = lint(capsys)
    assert rc == 1
    assert "config.json" in out and "pre_signing" in out
