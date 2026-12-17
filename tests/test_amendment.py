"""Amendment candidates (#528): the gate, the merge, the flow."""

import pytest

from scar import cli, hosts
from scar.actor import Actor, has_stamp
from scar.cli import main
from scar.model import parse_scar_text
from scar.record import amendable_hash
from scar.store import (ScarStore, SignedRecordWouldChange, UnrecordedRewrite,
                        check_active_rewrite, init_scars, write_active_scar)

ACTIVE = """\
---
id: 3
type: deadend
title: Tried X, failed
severity: medium
confidence: 0.7
created: 2026-06-10
authors: ["claude-code"]
promoted_by: kibukx
anchors:
  - path: src/
evidence:
  - commit: abc1234
status: {status}
---

Why X failed.
"""


def amendment_text(base, *, amends="3", type_="deadend", title="Tried X, failed harder",
                   status="candidate", evidence="", body="Why X failed, in more detail."):
    return (f"---\namends: {amends}\namends_base: {base}\ntype: {type_}\ntitle: {title}\n"
            "severity: medium\nconfidence: 0.7\ncreated: 2026-06-11\n"
            'authors: ["claude-code"]\nanchors:\n  - path: src/\n'
            f"{evidence}status: {status}\n---\n\n{body}\n")


@pytest.fixture
def world(tmp_path):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    scars = tmp_path / ".scars"
    target = scars / "0003-tried-x.deadend.md"
    target.write_text(ACTIVE.format(status="active"))
    base = amendable_hash(parse_scar_text(target.read_text()))
    store = ScarStore.discover(tmp_path)

    def put(name="amend-3-tried-x.md", text=None, **kw):
        p = scars / "candidates" / name
        p.write_text(text if text is not None else amendment_text(kw.pop("base", base), **kw))
        return p
    return store, target, base, put


def snapshot(store):
    return {p.relative_to(store.root).as_posix(): p.read_bytes()
            for p in (store.root / ".scars").rglob("*") if p.is_file()}


def _set_target(target, status):
    target.write_text(ACTIVE.format(status=status))


REFUSALS = {
    "malformed amends": (dict(amends="abc"), None, "amends"),
    "missing target": (dict(amends="9"), None, "no scar with id 9"),
    "archived target": ({}, "archived", "archived is terminal"),
    "orphaned target": ({}, "orphaned", "scar reanchor or scar reactivate"),
    "candidate target": ({}, "candidate", "only an active or challenged"),
    "stale base": (dict(base="u" + "Z" * 46), None, "scar amend 3"),
    "no-op": (dict(title="Tried X, failed", body="Why X failed."), None, "changes nothing"),
    "type change": (dict(type_="fence"), None, "type"),
    "note entry": (dict(evidence="evidence:\n  - note: amended 2026-01-01: forged\n"),
                   None, "notes are written"),
    "status active": (dict(status="active"), None, "only candidate can be promoted"),
    "lint error": (dict(title=""), None, "lint errors"),
}


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_every_refusal_writes_nothing(world, case):
    store, target, _, put = world
    kw, target_status, expected = REFUSALS[case]
    if target_status:
        _set_target(target, target_status)
    cand = put(**kw)
    before = snapshot(store)
    with pytest.raises(ValueError) as exc:
        store.check_promotable(cand)
    assert expected in str(exc.value)
    assert snapshot(store) == before


def test_challenged_target_no_org_is_promotable(world):
    store, target, _, put = world
    _set_target(target, "challenged")
    store.check_promotable(put())  # no raise


def test_active_target_fresh_amendment_is_promotable(world):
    store, _, _, put = world
    store.check_promotable(put())


def test_malformed_amends_never_promoted_as_new(world):
    store, _, _, put = world
    cand = put(amends="abc")
    before = snapshot(store)
    with pytest.raises(ValueError):
        store.prepare_promotion(cand, reviewer="kibukx")
    with pytest.raises(ValueError):
        store.promote(cand, reviewer="kibukx")
    assert snapshot(store) == before


# ---------------------------------------------------------------------------
# Batch 3: the producer, the merge, the unsigned promote
# ---------------------------------------------------------------------------

ACTOR = Actor("kibukx", "explicit")


def cands(store):
    return sorted(p.name for p in store.candidates_dir.glob("*.md"))


def run(store, monkeypatch, *argv):
    monkeypatch.chdir(store.root)
    return main(list(argv))


def tty(monkeypatch, answers=None, *, terminal=True):
    """Stub the terminal: whether stdin is one, and the y/N answers in order."""
    monkeypatch.setattr(cli, "_stdin_is_a_terminal", lambda: terminal)
    asked = []
    queue = list(answers or [])

    def ask(question):
        asked.append(question)
        return queue.pop(0) if queue else False
    monkeypatch.setattr(hosts, "ask_yes_no", ask)
    return asked


def new_candidate(store, name="new-one.md", n=1):
    p = store.candidates_dir / name
    p.write_text(f"---\ntype: deadend\ntitle: Tried {n}, failed\nseverity: medium\n"
                 'confidence: 0.7\ncreated: 2026-06-10\nauthors: ["claude-code"]\n'
                 "anchors:\n  - path: src/\nevidence:\n  - commit: abc1234\n"
                 f"status: candidate\n---\n\nWhy {n} failed.\n")
    return p


# -- 3.1 the producer --------------------------------------------------------

ANCHORED = ACTIVE.replace("  - path: src/\n",
                          "  - path: src/\n  - pattern: \"foo\\(\"\n  - symbol: mod.func\n"
                          "  - command: \"rm -rf\"\n")


def test_amend_scaffold_roundtrip(world, monkeypatch, capsys):
    store, target, _, _ = world
    target.write_text(ANCHORED.format(status="active"))
    before_target = target.read_bytes()
    assert run(store, monkeypatch, "amend", "3") == 0
    assert cands(store) == ["amend-3-tried-x-failed.md"]
    assert "scar promote amend-3-tried-x-failed.md" in capsys.readouterr().out
    assert target.read_bytes() == before_target
    path = store.candidates_dir / "amend-3-tried-x-failed.md"
    cand = parse_scar_text(path.read_text())
    tgt = parse_scar_text(target.read_text())
    assert (cand.path_anchors, cand.pattern_anchors, cand.symbol_anchors,
            cand.command_anchors) == (tgt.path_anchors, tgt.pattern_anchors,
                                      tgt.symbol_anchors, tgt.command_anchors)
    assert cand.amends == 3 and cand.amends_base == amendable_hash(tgt)
    assert cand.status == "candidate" and cand.authors == ["<your-runtime>"]
    assert cand.promoted_by == "" and cand.id is None
    # unreplaced placeholder is a lint error
    assert any("placeholder" in f.message or "author" in f.message
               for f in __import__("scar.lint", fromlist=["x"]).lint_text(path.read_text())
               if f.level == "error")
    path.write_text(path.read_text().replace('"<your-runtime>"', '"claude-code"')
                    .replace("Why X failed.", "Why X failed, said better."))
    assert run(store, monkeypatch, "lint") == 0
    assert run(store, monkeypatch, "promote", path.name, "--yes", "--reviewer", "k") == 0
    assert "said better" in target.read_text()
    assert cands(store) == []


@pytest.mark.parametrize("case", ["missing", "archived", "orphaned", "candidate"])
def test_amend_refusals_write_nothing(world, monkeypatch, case, capsys):
    store, target, _, _ = world
    arg = "9" if case == "missing" else "3"
    if case != "missing":
        _set_target(target, case)
    before = snapshot(store)
    assert run(store, monkeypatch, "amend", arg) == 1
    assert snapshot(store) == before
    out = capsys.readouterr().out
    assert ("no scar with id 9" in out) if case == "missing" else (f"scar 3 is {case}" in out)


def test_amend_refuses_a_second_pending_amendment(world, monkeypatch, capsys):
    store, _, _, put = world
    put()
    before = snapshot(store)
    assert run(store, monkeypatch, "amend", "3") == 1
    assert snapshot(store) == before
    assert "candidates/amend-3-tried-x.md already amends scar 3" in capsys.readouterr().out


def test_amend_exclusive_create(world, monkeypatch, capsys):
    store, _, _, put = world
    existing = put(name="amend-3-tried-x-failed.md", amends="4")  # another scar's amendment
    kept = existing.read_bytes()
    assert run(store, monkeypatch, "amend", "3") == 1
    assert existing.read_bytes() == kept
    assert "already exists" in capsys.readouterr().out


def test_amend_has_a_channel():
    from test_output_channels import _leaves
    sub = [p for path, p in _leaves(cli.build_parser()) if path and path[-1] == "amend"]
    assert sub and sub[0].get_default("channel") is cli.Channel.HUMAN


# -- 3.3 the merge -------------------------------------------------------------

def prepared(store, put, **kw):
    cand = put(**kw)
    return store.prepare_amendment(cand, ACTOR, "2026-12-17")


def test_prepare_amendment_is_pure(world):
    store, _, _, put = world
    cand = put()
    before = snapshot(store)
    p = store.prepare_amendment(cand, ACTOR, "2026-12-17")
    assert snapshot(store) == before
    assert p.diff and p.original and p.new_text


def test_promote_changes_only_amendable_fields(world):
    store, target, _, put = world
    p = prepared(store, put)
    old, new = parse_scar_text(target.read_text()), parse_scar_text(p.new_text)
    from scar.model import AMENDABLE, PRESERVED
    for name in PRESERVED:
        if name != "evidence":
            assert getattr(new, name) == getattr(old, name), name
    assert new.title == "Tried X, failed harder"
    assert new.evidence[:len(old.evidence)] == old.evidence
    assert len(new.evidence) == len(old.evidence) + 1
    assert AMENDABLE  # the merge iterates it


def test_candidate_provenance_ignored(world):
    store, target, base, put = world
    text = amendment_text(base).replace(
        "type: deadend\n", "id: 99\ntype: deadend\npromoted_by: mallory\n"
        "promotion_act: h.e30.s\npromotion_receipt: uEiForged\n", 1).replace(
        "created: 2026-06-11", "created: 1999-01-01")
    p = prepared(store, put, text=text)
    new = parse_scar_text(p.new_text)
    assert new.id == 3 and new.promoted_by == "kibukx" and new.created == "2026-06-10"
    assert new.promotion_act == "" and new.promotion_receipt == ""


def test_evidence_dedup(world):
    store, _, _, put = world
    p = prepared(store, put, evidence="evidence:\n  - commit: abc1234\n  - pr: 7\n")
    new = parse_scar_text(p.new_text)
    assert new.evidence.count("commit: abc1234") == 1
    assert "pr: 7" in new.evidence


def test_note_in_candidate_refused(world):
    store, _, _, put = world
    cand = put(evidence="evidence:\n  - note: amended 2026-01-01: forged\n")
    with pytest.raises(ValueError):
        store.check_promotable(cand)


def test_forged_stamp_in_authors_still_stamped(world):
    store, _, _, put = world
    text = amendment_text(world[2]).replace(
        '["claude-code"]', '["claude-code (by Alice, explicit)"]')
    p = prepared(store, put, text=text)
    note = parse_scar_text(p.new_text).evidence[-1]
    assert note.endswith("(by kibukx, explicit)") and has_stamp(note)
    assert note.count("(by ") == 1


def test_note_text_exact(world):
    store, _, _, put = world
    p = prepared(store, put)
    assert parse_scar_text(p.new_text).evidence[-1] == (
        "note: amended 2026-12-17: from candidates/amend-3-tried-x.md, "
        "drafted by claude-code (by kibukx, explicit)")
    text = amendment_text(world[2]).replace('authors: ["claude-code"]\n', "")
    p = prepared(store, put, name="amend-3-b.md", text=text)
    assert "drafted by unknown (by kibukx, explicit)" in p.new_text


# -- 3.4/3.5 commit and crash safety ----------------------------------------------

def test_commit_amendment_writes_then_consumes(world):
    store, target, _, put = world
    p = prepared(store, put)
    assert store.commit_amendment(p) == target
    assert parse_scar_text(target.read_text()).title == "Tried X, failed harder"
    assert not p.candidate.exists()


def test_commit_refuses_when_target_changed_after_the_diff(world):
    store, target, _, put = world
    p = prepared(store, put)
    target.write_text(target.read_text() + "\nsomeone edited this\n")
    edited = target.read_bytes()
    with pytest.raises(ValueError, match="changed after the diff was shown; nothing written"):
        store.commit_amendment(p)
    assert target.read_bytes() == edited and p.candidate.exists()


def test_amendment_without_note_refused(world):
    store, target, _, put = world
    p = prepared(store, put)
    unnoted = parse_scar_text(p.new_text)
    unnoted.evidence = unnoted.evidence[:-1]
    before = target.read_bytes()
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(target, unnoted.to_text())
    assert target.read_bytes() == before


def test_crash_between_write_and_unlink(world, monkeypatch):
    store, target, _, put = world
    p = prepared(store, put)

    def boom(self, *a, **k):
        raise OSError("disk gone")
    monkeypatch.setattr(type(p.candidate), "unlink", boom)
    with pytest.raises(OSError):
        store.commit_amendment(p)
    monkeypatch.undo()
    assert p.candidate.exists() and "harder" in target.read_text()
    with pytest.raises(ValueError):          # stale now: promote refuses it
        store.check_promotable(p.candidate)
    from scar.lint import amendment_findings
    found = amendment_findings([(p.candidate.name, store._parse_candidate_file(p.candidate))],
                               [(target.name, parse_scar_text(target.read_text()))])
    assert found and all(f.level in ("warning", "error") for _, f in found)


def test_no_org_matching_act_refused_prewrite(world):
    store, target, _, put = world
    import base64
    import json as _json
    from scar.record import record_hash
    scar = parse_scar_text(target.read_text())
    payload = base64.urlsafe_b64encode(
        _json.dumps({"inputs_hash": record_hash(scar)}).encode()).rstrip(b"=").decode()
    scar.promotion_act = f"h.{payload}.s"
    target.write_text(scar.to_text())
    p = prepared(store, put)
    before = snapshot(store)
    with pytest.raises(SignedRecordWouldChange):
        check_active_rewrite(p.target, p.new_text)
    assert snapshot(store) == before


# -- 3.6 the promote acceptance -----------------------------------------------------

def test_new_only_batch_no_prompt_non_tty(world, monkeypatch):
    store, *_ = world
    asked = tty(monkeypatch, terminal=False)
    new_candidate(store)
    assert run(store, monkeypatch, "promote", "new-one.md", "--reviewer", "k") == 0
    assert asked == []


def test_amendment_decline_exit_1_untouched(world, monkeypatch, capsys):
    store, target, _, put = world
    cand = put()
    tty(monkeypatch, [False])
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k") == 1
    assert snapshot(store) == before
    assert "nothing promoted: the amendment to scar 3 was declined" in capsys.readouterr().out


def test_mixed_batch_decline_promotes_nothing(world, monkeypatch):
    store, _, _, put = world
    cand = put()
    new_candidate(store)
    tty(monkeypatch, [False])
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", "new-one.md", cand.name, "--reviewer", "k") == 1
    assert snapshot(store) == before


def test_amendment_non_tty_without_yes_refuses(world, monkeypatch, capsys):
    store, _, _, put = world
    cand = put()
    asked = tty(monkeypatch, terminal=False)
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k") == 1
    assert snapshot(store) == before and asked == []
    out = capsys.readouterr().out
    assert "refusing to promote: 1 amendment(s) change active scars and need a yes" in out
    assert "--- .scars/0003-tried-x.deadend.md (now)" in out   # diff printed first


def test_yes_skips_prompt_diff_still_printed(world, monkeypatch, capsys):
    store, target, _, put = world
    cand = put()
    asked = tty(monkeypatch, terminal=False)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 0
    out = capsys.readouterr().out
    assert asked == [] and "+++ .scars/0003-tried-x.deadend.md (amended)" in out
    assert "amended scar 3: .scars/0003-tried-x.deadend.md (from candidates/amend-3-tried-x.md)" in out
    assert "harder" in target.read_text() and not cand.exists()


def test_prompt_wording_and_accept(world, monkeypatch, capsys):
    store, target, _, put = world
    cand = put()
    asked = tty(monkeypatch, [True])
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k") == 0
    assert asked == ["amend scar 3 as shown?"]
    out = capsys.readouterr().out
    assert ("amendment to scar 3 (.scars/0003-tried-x.deadend.md) "
            "from candidates/amend-3-tried-x.md:") in out
    assert "harder" in target.read_text()


def test_two_amendments_same_target_refused_up_front(world, monkeypatch):
    store, _, base, put = world
    a = put(name="amend-3-a.md")
    b = put(name="amend-3-b.md", title="Another title")
    tty(monkeypatch, [True, True])
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", a.name, b.name, "--yes", "--reviewer", "k") == 1
    assert snapshot(store) == before


def test_forged_base_accepted_by_design(world, monkeypatch):
    store, target, _, put = world
    cand = put()  # base copied from the current target, body drafted from nothing
    tty(monkeypatch)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 0


def test_diff_escapes_controls(world, monkeypatch, capsys):
    store, _, _, put = world
    cand = put(title="T\x1b[2Kx\u202e", body="line\x1b one\rtwo\x7f")
    tty(monkeypatch, terminal=False)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 0
    out = capsys.readouterr().out
    assert "\\x1b" in out
    assert not any(c in out for c in ("\x1b", "\r", "\x7f", "\u202e"))


def test_existing_report_strings_unchanged(world, monkeypatch, capsys):
    store, *_ = world
    tty(monkeypatch, terminal=False)
    new_candidate(store)
    assert run(store, monkeypatch, "promote", "new-one.md", "--reviewer", "k") == 0
    out = capsys.readouterr().out
    assert "promoted -> .scars/0004-new-one.deadend.md" in out and "amended" not in out


def test_mixed_batch_ids_n_n_plus_1_via_cli(world, monkeypatch):
    store, target, _, put = world
    new_candidate(store, "a-new.md", 1)
    cand = put()
    new_candidate(store, "z-new.md", 2)
    tty(monkeypatch)
    assert run(store, monkeypatch, "promote", "a-new.md", cand.name, "z-new.md",
               "--yes", "--reviewer", "k") == 0
    names = sorted(p.name for p in store.scars_dir.glob("0*.md"))
    assert names == ["0003-tried-x.deadend.md", "0004-a-new.deadend.md",
                     "0005-z-new.deadend.md"]


def test_amendment_under_an_org_is_refused_until_signed_in_place(world, monkeypatch, capsys):
    import json as _json
    store, *_ , put = world
    cand = put()
    (store.scars_dir / "config.json").write_text(_json.dumps({"org": "uEiX" + "A" * 43,
                                                              "signed_from": 1}))
    tty(monkeypatch, [True])
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 1
    assert snapshot(store) == before


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_every_refusal_exits_1_through_promote_and_writes_nothing(
        world, monkeypatch, case):
    store, target, _, put = world
    kw, target_status, _ = REFUSALS[case]
    if target_status:
        _set_target(target, target_status)
    cand = put(**kw)
    tty(monkeypatch)
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 1
    assert snapshot(store) == before


def test_signed_target_without_an_org_refuses_the_whole_mixed_batch(
        world, monkeypatch, capsys):
    import base64
    import json as _json
    from scar.record import record_hash
    store, target, _, put = world
    scar = parse_scar_text(target.read_text())
    payload = base64.urlsafe_b64encode(
        _json.dumps({"inputs_hash": record_hash(scar)}).encode()).rstrip(b"=").decode()
    scar.promotion_act = f"h.{payload}.s"
    target.write_text(scar.to_text())
    new_candidate(store)
    cand = put()
    tty(monkeypatch)
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", "new-one.md", cand.name, "--yes",
               "--reviewer", "k") == 1
    assert snapshot(store) == before
    assert "nothing promoted" in capsys.readouterr().out
