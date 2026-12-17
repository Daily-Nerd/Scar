"""Review fixes for amendment candidates (#528): each test was red first."""

import json

import pytest

from scar import store as store_module
from scar.actor import note_safe
from scar.lint import amendment_findings, amendment_verdict
from scar.model import parse_scar_text
from scar.store import ScarStore

from test_amendment import (ACTIVE, ACTOR, amendable_hash, amendment_text, cands,
                            new_candidate, run, tty)
from test_amendment import world as amend_world  # noqa: F401  (fixture)

@pytest.fixture
def world(request):
    return request.getfixturevalue("amend_world")


ORG = "uEiARDVf_JDy-0rOjSM1lEH6YMSEdD2RQiuviL-AsSVLq4A"


def lint_json(store, monkeypatch, capsys):
    capsys.readouterr()
    rc = run(store, monkeypatch, "lint", "--json")
    return rc, json.loads(capsys.readouterr().out)


# -- F2: a candidate symlinked outside candidates/ is a finding, not a crash --

def test_lint_reports_a_symlinked_candidate_as_a_file_finding(world, monkeypatch, capsys):
    store, _, _, _ = world
    outside = store.root / "outside.md"
    outside.write_text(new_candidate(store, "plain.md").read_text())
    (store.candidates_dir / "plain.md").unlink()
    (store.candidates_dir / "linked.md").symlink_to(outside)
    rc, data = lint_json(store, monkeypatch, capsys)
    assert rc == 1
    assert any(f["file"].endswith("linked.md") and f["level"] == "error"
               and "not inside" in f["message"] for f in data["findings"])
    assert ".scars/candidates/linked.md" in data["failed_files"]
    capsys.readouterr()
    assert run(store, monkeypatch, "lint") == 1
    assert "not inside" in capsys.readouterr().out


def test_promote_refuses_the_same_file_with_the_same_words(world, monkeypatch, capsys):
    store, _, _, _ = world
    outside = store.root / "outside.md"
    outside.write_text(new_candidate(store, "plain.md").read_text())
    (store.candidates_dir / "plain.md").unlink()
    (store.candidates_dir / "linked.md").symlink_to(outside)
    capsys.readouterr()
    assert run(store, monkeypatch, "promote", "linked.md", "--reviewer", "k") == 1
    assert "not inside" in capsys.readouterr().out


# -- F3: only a pending (status candidate) amendment is judged -----------------

def test_archived_amendment_candidate_is_not_judged(world, monkeypatch, capsys):
    store, target, base, put = world
    put(status="archived", type_="fence")        # would be a type error if judged
    rc, data = lint_json(store, monkeypatch, capsys)
    assert rc == 0, data["findings"]
    assert data["amendments"] == []
    cand = parse_scar_text(put(status="archived", type_="fence").read_text())
    assert amendment_verdict(cand, [parse_scar_text(target.read_text())]).errors == ()
    assert amendment_findings([("c.md", cand)], [("t.md", parse_scar_text(target.read_text()))]) == []


def test_amend_picks_a_free_name_when_an_archived_draft_holds_it(world, monkeypatch, capsys):
    store, target, base, put = world
    put("amend-3-tried-x-failed.md", status="archived")
    capsys.readouterr()
    assert run(store, monkeypatch, "amend", "3") == 0
    assert (store.candidates_dir / "amend-3-tried-x-failed-2.md").exists()
    assert "amend-3-tried-x-failed-2.md" in capsys.readouterr().out
    # the archived history is untouched
    assert parse_scar_text((store.candidates_dir / "amend-3-tried-x-failed.md").read_text()).status == "archived"


# -- F5: the diff is against the file's real bytes ----------------------------

def test_diff_shows_what_the_rewrite_drops(world):
    store, target, base, put = world
    target.write_text(ACTIVE.format(status="active").replace(
        "promoted_by: kibukx\n", "promoted_by: kibukx\nowner: team-payments   # custom key\n"
    ).replace("anchors:", "# keep this comment\nanchors:"))
    p = put(base=amendable_hash(parse_scar_text(target.read_text())))
    prepared = store.prepare_amendment(p, ACTOR, "2026-12-17")
    text = "\n".join(prepared.diff)
    assert "-owner: team-payments   # custom key" in text
    assert "-# keep this comment" in text


def test_diff_shows_the_status_line_moving(world):
    store, target, base, put = world
    text = ACTIVE.format(status="active")
    target.write_text(text.replace("status: active\n", "").replace(
        "severity: medium\n", "status: active\nseverity: medium\n"))
    p = put(base=amendable_hash(parse_scar_text(target.read_text())))
    prepared = store.prepare_amendment(p, ACTOR, "2026-12-17")
    diff = prepared.diff
    assert any(line.startswith("-status: active") for line in diff)
    assert any(line.startswith("+status: active") for line in diff)


# -- F6: one read of the target ------------------------------------------------

def _race(monkeypatch, target, edit):
    orig = store_module.read_scar_text
    state = {"done": False}

    def racy(path, keep_newlines=False):
        if keep_newlines and path.resolve() == target.resolve() and not state["done"]:
            state["done"] = True
            target.write_text(edit(target.read_text()))
        return orig(path, keep_newlines=keep_newlines)
    monkeypatch.setattr(store_module, "read_scar_text", racy)


def test_a_change_between_the_reads_is_refused_not_overwritten(world, monkeypatch):
    store, target, base, put = world
    p = put()
    _race(monkeypatch, target, lambda t: t.replace("severity: medium", "severity: high"))
    with pytest.raises(ValueError, match="changed"):
        store.prepare_amendment(p, ACTOR, "2026-12-17")
    assert "severity: high" in target.read_text()


def test_a_non_amendable_change_between_the_reads_is_kept(world, monkeypatch):
    store, target, base, put = world
    p = put()
    _race(monkeypatch, target,
          lambda t: t.replace("  - commit: abc1234\n", "  - commit: abc1234\n  - issue: 77\n"))
    prepared = store.prepare_amendment(p, ACTOR, "2026-12-17")
    assert "issue: 77" in prepared.new_text
    store.commit_amendment(prepared)
    assert "issue: 77" in target.read_text()


# -- F7: no mid-batch stop on the re-read guard --------------------------------

def _two_scars(world):
    store, target, base, put = world
    second = store.scars_dir / "0004-tried-y.deadend.md"
    second.write_text(ACTIVE.format(status="active").replace("id: 3", "id: 4")
                      .replace("Tried X", "Tried Y"))
    base2 = amendable_hash(parse_scar_text(second.read_text()))
    c1 = put("amend-3-a.md")
    c2 = store.candidates_dir / "amend-4-b.md"
    c2.write_text(amendment_text(base2, amends="4", title="Tried Y, failed harder"))
    return store, target, second, c1, c2


def test_a_target_changed_during_a_later_prompt_writes_nothing(world, monkeypatch, capsys):
    store, target, second, c1, c2 = _two_scars(world)
    answers = {"n": 0}
    monkeypatch.setattr("scar.cli._stdin_is_a_terminal", lambda: True)

    def ask(question):
        answers["n"] += 1
        if answers["n"] == 2:
            second.write_text(second.read_text().replace("severity: medium", "severity: high"))
        return True
    monkeypatch.setattr("scar.hosts.ask_yes_no", ask)
    before = target.read_bytes()
    assert run(store, monkeypatch, "promote", c1.name, c2.name, "--reviewer", "k") == 1
    assert target.read_bytes() == before            # the first amendment was NOT written
    assert c1.exists() and c2.exists()
    assert "nothing promoted" in capsys.readouterr().out


def test_a_late_refusal_reports_how_far_the_batch_got(world, monkeypatch, capsys):
    store, target, second, c1, c2 = _two_scars(world)
    tty(monkeypatch)
    real = ScarStore.commit_amendment
    calls = {"n": 0}

    def flaky(self, prepared):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("scar 4 changed after the diff was shown; nothing written")
        return real(self, prepared)
    monkeypatch.setattr(ScarStore, "commit_amendment", flaky)
    assert run(store, monkeypatch, "promote", c1.name, c2.name, "--yes", "--reviewer", "k") == 1
    out = capsys.readouterr().out
    assert "promoted 1 of 2" in out
    assert "harder" in target.read_text() and c2.exists()


def test_check_active_rewrite_docstring_does_not_claim_a_refusal_never_lands_mid_batch():
    doc = store_module.check_active_rewrite.__doc__
    assert "never lands mid-batch" not in doc


# -- F8: note_safe drops invisible format characters ---------------------------

@pytest.mark.parametrize("ch", ["\u202e", "\u200b", "\u200d", "\u2066", "\ufeff", "\u00ad", "\x85"])
def test_note_safe_removes_format_and_c1_characters(ch):
    assert note_safe(f"a{ch}b") in ("ab", "a b")
    assert ch not in note_safe(f"a{ch}b")


# -- F9: the verdict knows the org ---------------------------------------------

def _org(store):
    (store.scars_dir / "config.json").write_text(json.dumps({"org": ORG, "signed_from": 1}))


def test_verdict_refuses_a_challenged_target_under_an_org():
    target = parse_scar_text(ACTIVE.format(status="challenged"))
    base = __import__("scar.record", fromlist=["x"]).amendable_hash(target)
    cand = parse_scar_text(amendment_text(base))
    assert amendment_verdict(cand, [target]).errors == ()
    errors = amendment_verdict(cand, [target], org=ORG).errors
    assert errors and "only an active scar" in errors[0]


def test_promote_amend_lint_agree_on_a_challenged_target_under_an_org(world, monkeypatch, capsys):
    store, target, base, put = world
    target.write_text(ACTIVE.format(status="challenged"))
    _org(store)
    capsys.readouterr()
    assert run(store, monkeypatch, "amend", "3") == 1
    assert "only an active scar" in capsys.readouterr().out
    assert cands(store) == []
    cand = put()
    with pytest.raises(ValueError, match="only an active scar"):
        store.check_promotable(cand)
    _, data = lint_json(store, monkeypatch, capsys)
    assert any("only an active scar" in f["message"] and f["file"].endswith(cand.name)
               for f in data["findings"])


def test_a_challenged_target_without_an_org_is_still_amendable(world, monkeypatch):
    store, target, base, put = world
    target.write_text(ACTIVE.format(status="challenged"))
    assert run(store, monkeypatch, "amend", "3") == 0
    (store.candidates_dir / cands(store)[0]).unlink()
    store.check_promotable(put())


# -- F11: a duplicate amends key is ambiguous -----------------------------------

def test_duplicate_amends_key_is_a_lint_error(world, monkeypatch, capsys):
    store, target, base, put = world
    text = amendment_text(base).replace("amends: 3\n", "amends: 3\namends: 4\n")
    put(text=text)
    rc, data = lint_json(store, monkeypatch, capsys)
    assert rc == 1
    assert any("amends" in f["message"] and "more than once" in f["message"]
               for f in data["findings"])
    cand = parse_scar_text(text)
    assert cand.is_amendment and cand.amends is None
    with pytest.raises(ValueError):
        store.check_promotable(store.candidates_dir / "amend-3-tried-x.md")


# -- R4: with no org, a signed target is judged by the one gate rule -------------

def _sign_target(target):
    import base64
    import json as _json
    from scar.record import record_hash
    scar = parse_scar_text(target.read_text())
    payload = base64.urlsafe_b64encode(
        _json.dumps({"inputs_hash": record_hash(scar)}).encode()).rstrip(b"=").decode()
    scar.promotion_act = f"h.{payload}.s"
    target.write_text(scar.to_text())


def test_verdict_refuses_a_record_change_under_a_matching_act_without_an_org():
    from scar.record import amendable_hash
    target = parse_scar_text(ACTIVE.format(status="active"))
    target.promotion_act = "x"
    import base64
    import json as _json
    from scar.record import record_hash
    payload = base64.urlsafe_b64encode(
        _json.dumps({"inputs_hash": record_hash(target)}).encode()).rstrip(b"=").decode()
    target.promotion_act = f"h.{payload}.s"
    cand = parse_scar_text(amendment_text(amendable_hash(target)))
    errors = amendment_verdict(cand, [target]).errors
    assert errors and "is signed: this rewrite would change its record" in errors[0]


def test_promote_amend_lint_agree_on_a_signed_target_without_an_org(world, monkeypatch, capsys):
    store, target, base, put = world
    _sign_target(target)
    cand = put()
    with pytest.raises(ValueError, match="is signed: this rewrite would change its record"):
        store.check_promotable(cand)
    _, data = lint_json(store, monkeypatch, capsys)
    assert any("is signed: this rewrite would change its record" in f["message"]
               and f["file"].endswith(cand.name) for f in data["findings"])
    capsys.readouterr()
    assert run(store, monkeypatch, "promote", cand.name, "--reviewer", "k") == 1
    assert "is signed: this rewrite would change its record" in capsys.readouterr().out
    assert cands(store) == [cand.name]


def test_a_signed_target_is_amendable_when_the_record_does_not_change(world, monkeypatch):
    store, target, base, put = world
    _sign_target(target)
    text = amendment_text(amendable_hash(parse_scar_text(target.read_text())),
                          title="Tried X, failed", body="Why X failed.",
                          evidence="evidence:\n  - url: https://example.com/a\n")
    store.check_promotable(put(text=text))  # no raise


# -- R5: amendment keys belong on candidates only ---------------------------------

@pytest.mark.parametrize("status", ["active", "challenged", "orphaned"])
@pytest.mark.parametrize("keys", ["amends: 3\n", "amends: 3\namends_base: " + "u" * 4 + "\n",
                                  "amends: abc\n"])
def test_a_numbered_scar_with_amendment_keys_is_a_lint_error(status, keys):
    from scar.lint import lint_text
    text = ACTIVE.format(status=status).replace("---\n", "---\n" + keys, 1)
    errors = [f.message for f in lint_text(text) if f.level == "error"]
    assert any("amendment keys" in m and status in m for m in errors), errors


def test_the_evidence_warning_is_kept_on_a_scar_that_is_not_a_judged_candidate():
    from scar.lint import lint_text
    text = ACTIVE.format(status="active").replace("---\n", "---\namends: 3\n", 1)
    text = "\n".join(line for line in text.split("\n")
                     if not line.strip().startswith(("- commit", "- note", "- url",
                                                     "- pr", "- issue", "evidence:")))
    assert any("no evidence links" in f.message for f in lint_text(text))


def test_a_pending_amendment_candidate_keeps_its_free_pass_on_evidence():
    from scar.lint import lint_text
    base = amendable_hash(parse_scar_text(ACTIVE.format(status="active")))
    msgs = [f.message for f in lint_text(amendment_text(base))]
    assert not any("no evidence links" in m for m in msgs)
    assert not any("amendment keys" in m for m in msgs)


# -- an archived amendment keeps the keys it was read with -----------------------

@pytest.mark.parametrize("keys", [
    "amends: abc\n", "amends:\n", "amends: 0\n", "amends: 3\namends: 4\n",
    "amends: abc\namends_base: uAAAA\n", "amends_base: uAAAA\n"])
def test_archiving_an_amendment_keeps_its_keys_as_read(world, monkeypatch, capsys, keys):
    store, target, base, put = world
    cand = put(text=amendment_text(base, amends="3").replace("amends: 3\n", keys, 1)
               .replace(f"amends_base: {base}\n", ""))
    before = [ln for ln in cand.read_text().splitlines() if ln.startswith("amends")]
    assert run(store, monkeypatch, "archive", cand.name, "--reason", "r", "--reviewer", "k") == 0
    after = cand.read_text()
    assert [ln for ln in after.splitlines() if ln.startswith("amends")] == before
    assert "status: archived" in after


# -- two pending amendments for one scar ----------------------------------------

def test_lint_warns_when_two_pending_amendments_target_one_scar(world, monkeypatch, capsys):
    store, target, base, put = world
    put("amend-3-a.md")
    put("amend-3-b.md", title="Tried X, failed even harder")
    rc, data = lint_json(store, monkeypatch, capsys)
    warned = {f["file"].rsplit("/", 1)[-1]: f["message"] for f in data["findings"]
              if f["level"] == "warning" and "also targets scar 3" in f["message"]}
    assert set(warned) == {"amend-3-a.md", "amend-3-b.md"}, data["findings"]
    assert "amend-3-b.md" in warned["amend-3-a.md"] and "amend-3-a.md" in warned["amend-3-b.md"]
    assert rc == 0


def test_one_pending_amendment_per_scar_is_not_warned(world, monkeypatch, capsys):
    store, target, base, put = world
    put("amend-3-a.md")
    put("amend-3-b.md", status="archived")
    rc, data = lint_json(store, monkeypatch, capsys)
    assert not [f for f in data["findings"] if "also targets" in f["message"]]
