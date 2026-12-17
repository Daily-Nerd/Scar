"""Lifecycle policy per status (#442).

Which statuses fire, which can be signed and which lint judges for an act are
answered by the store's lifecycle table. These tests pin what each consumer
does for every status, so a change to any of those sets shows up here.
"""
import base64
import json
import subprocess

import pytest

from scar import config
from scar.lint import downgrade_findings
from scar.model import LIFECYCLE, STATUSES, Scar, policy
from scar.record import record_hash
from scar.signedpromote import SignedPromoteError, check_signable_status, resign_target
from scar.cli import main
from scar.store import LIFECYCLE_TRANSITIONS, PROMOTE_ONLY, ScarStore, init_scars, read_scar
from scar.verify import verify_store


def _act(inputs_hash: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"inputs_hash": inputs_hash}).encode()).rstrip(b"=").decode()
    return f"h.{payload}.s"


def _scar(status: str, sid: int = 1, **kw) -> Scar:
    base = dict(id=sid, type="fence", title=f"t{sid}", severity="medium", body="b",
                status=status, path_anchors=["src/a.py"], created="2026-06-10",
                authors=["claude-code"], evidence=["commit: abc1234"])
    base.update(kw)
    return Scar(**base)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """One numbered scar per status, ids in STATUSES order."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    for i, status in enumerate(STATUSES, start=1):
        (tmp_path / ".scars" / f"{i:04d}-s{i}.fence.md").write_text(
            _scar(status, i).to_text(), encoding="utf-8")
    return ScarStore.discover(tmp_path)


def _statuses(pairs) -> set[str]:
    return {s.status for _f, s in pairs}


FIRING = {"active", "challenged"}
SIGNABLE = {"active"}


def test_firing_covers_active_and_challenged(store):
    assert _statuses(store.firing()) == FIRING


def test_scan_fires_the_same_set_as_firing(store):
    firing, _broken = store.scan()
    assert _statuses(firing) == FIRING


def test_verify_store_reports_the_firing_set(store):
    assert {s.status for _f, s, _state in verify_store(store)} == FIRING


@pytest.mark.parametrize("status", STATUSES)
def test_check_signable_status(status):
    try:
        check_signable_status(_scar(status))
        accepted = True
    except SignedPromoteError:
        accepted = False
    assert accepted == (status in SIGNABLE)


def test_resign_target_takes_only_the_signable_status(store):
    for i, status in enumerate(STATUSES, start=1):
        try:
            resign_target(store, i)
            accepted = True
        except SignedPromoteError as exc:
            assert "only an active scar is signed" in str(exc)
            accepted = False
        assert accepted == (status in SIGNABLE), status


SIGNED_FROM_1 = config.Config(org="org-id", signed_from=1)
ACT_KINDS = {
    "act-unreadable": lambda s: _scar(s, promotion_act="not-a-jws"),
    "act-stale": lambda s: _scar(s, promotion_act=_act("uOTHER")),
    "act-missing": lambda s: _scar(s),
}


def _act_errors(scar: Scar) -> list:
    return [f for _rel, f in downgrade_findings([("s.md", scar)], SIGNED_FROM_1, 4)]


@pytest.mark.parametrize("kind", sorted(ACT_KINDS))
@pytest.mark.parametrize("status", ["active", "challenged", "orphaned"])
def test_lint_judges_the_act_of_a_live_status(kind, status):
    (finding,) = _act_errors(ACT_KINDS[kind](status))
    assert finding.level == "error"


def test_a_matching_act_is_never_an_error():
    for status in STATUSES:
        scar = _scar(status)
        scar.promotion_act = _act(record_hash(scar))
        assert _act_errors(scar) == [], status


# --- the table owns the policy (#442) -----------------------------------------

ACT_JUDGED = {"active", "challenged", "orphaned"}


def test_the_table_names_every_status_once():
    assert set(LIFECYCLE) == set(STATUSES)
    assert {s for s, p in LIFECYCLE.items() if p.fires} == FIRING
    assert {s for s, p in LIFECYCLE.items() if p.signable} == SIGNABLE
    assert {s for s, p in LIFECYCLE.items() if p.act_judged} == ACT_JUDGED
    assert LIFECYCLE_TRANSITIONS == {s: p.moves for s, p in LIFECYCLE.items()}


@pytest.mark.parametrize("kind", sorted(ACT_KINDS))
@pytest.mark.parametrize("status", ["archived", "candidate", "template"])
def test_lint_does_not_judge_the_act_of_a_status_that_is_never_signed(kind, status):
    """Behavior change (#442): an archived scar is terminal and never fires, so
    no command can sign it and an act error on it could never be cleared. A
    numbered file with status candidate or template is not a promoted scar."""
    assert _act_errors(ACT_KINDS[kind](status)) == []


def test_an_unknown_status_has_no_policy():
    p = policy("bogus")
    assert (p.moves, p.fires, p.signable, p.act_judged) == ((), False, False, False)


def test_act_error_on_active_names_resign():
    for kind, make in ACT_KINDS.items():
        (finding,) = _act_errors(make("active"))
        assert finding.message.endswith("; run scar resign --id 1"), kind


@pytest.mark.parametrize("status", ["challenged", "orphaned"])
def test_act_error_outside_active_names_reactivate_then_resign(status):
    for kind, make in ACT_KINDS.items():
        (finding,) = _act_errors(make(status))
        assert finding.message.endswith(
            "; run scar reactivate 1 --reason ..., then scar resign --id 1"), (kind, status)


def _clears_act_errors(status: str) -> bool:
    """A status whose act errors some command clears: it is signable (resign),
    or lint does not judge it, or a command moves it to such a status."""
    seen: set[str] = set()
    todo = [status]
    while todo:
        s = todo.pop()
        if s in seen:
            continue
        seen.add(s)
        p = LIFECYCLE[s]
        if p.signable or not p.act_judged:
            return True
        todo.extend(n for n in p.moves if (s, n) not in PROMOTE_ONLY)
    return False


def test_every_act_error_lint_can_raise_has_a_command_that_clears_it():
    for status, p in LIFECYCLE.items():
        if p.act_judged:
            assert _clears_act_errors(status), (
                f"lint judges the act of {status} scars, but no command moves "
                "one to a status that can be signed or is not judged")


# --- every edge of the table has a command (#442) -----------------------------

@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "src/a.py"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    return tmp_path


LIVE, DEAD = "src/a.py", "src/gone.py"


def _put(repo, status: str, anchor: str = LIVE, **kw):
    f = repo / ".scars" / "0001-s1.fence.md"
    kw.setdefault("path_anchors", [anchor])
    f.write_text(_scar(status, 1, **kw).to_text(), encoding="utf-8")
    return f


# How the CLI reaches each target status. A new edge whose target has no entry
# here fails below: the table allows a move no command makes.
REACHES = {
    "challenged": lambda: main(["challenge", "1", "--reason", "r"]),
    "archived": lambda: main(["archive", "1", "--reason", "r"]),
    "orphaned": lambda: main(["orphan", "--apply", "--id", "1", "--reason", "r"]),
    "active": lambda: main(["reactivate", "1", "--reason", "r"]),
}
EDGES = sorted((old, new) for old, p in LIFECYCLE.items() for new in p.moves
               if (old, new) not in PROMOTE_ONLY)


@pytest.mark.parametrize(("old", "new"), EDGES)
def test_every_edge_in_the_table_has_a_command(repo, old, new, capsys):
    if old == "candidate":
        assert new == "archived", (old, new)
        f = repo / ".scars" / "candidates" / "c.md"
        f.write_text(_scar("candidate", id=None).to_text(), encoding="utf-8")
        assert main(["archive", "c", "--reason", "r"]) == 0
    else:
        assert new in REACHES, f"no command moves a scar to {new} ({old} -> {new})"
        f = _put(repo, old, DEAD if new == "orphaned" else LIVE)
        assert REACHES[new]() == 0, capsys.readouterr().out
    assert read_scar(f).status == new


# --- scar reactivate (#442) ----------------------------------------------------

@pytest.mark.parametrize("old", ["challenged", "orphaned"])
def test_reactivate_returns_a_scar_to_active_with_a_note(repo, old, capsys, monkeypatch):
    monkeypatch.setattr("scar.clock.today", lambda: "2026-12-01")
    f = _put(repo, old)
    assert main(["reactivate", "1", "--reason", "anchors back after revert"]) == 0
    scar = read_scar(f)
    assert scar.status == "active"
    assert scar.evidence[-1].startswith("note: active 2026-12-01: anchors back after revert (by ")
    out = capsys.readouterr().out
    assert "active ->" in out and "fires again" in out
    assert "resign" not in out


def test_reactivate_refuses_an_orphaned_scar_whose_anchors_are_all_dead(repo, capsys):
    f = _put(repo, "orphaned", DEAD)
    before = f.read_bytes()
    assert main(["reactivate", "1", "--reason", "r"]) == 1
    out = capsys.readouterr().out
    assert "every anchor of scar #1 is still dead" in out
    assert "scar archive 1" in out
    assert f.read_bytes() == before


def test_reactivate_refuses_an_orphaned_scar_without_git(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    f = _put(tmp_path, "orphaned")
    before = f.read_bytes()
    assert main(["reactivate", "1", "--reason", "r"]) == 1
    assert "git unavailable" in capsys.readouterr().out
    assert f.read_bytes() == before


def test_reactivate_a_challenged_scar_needs_no_git(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    f = _put(tmp_path, "challenged")
    assert main(["reactivate", "1", "--reason", "r"]) == 0
    assert read_scar(f).status == "active"


@pytest.mark.parametrize(("old", "says"), [
    ("active", "already active"), ("archived", "archived is terminal")])
def test_reactivate_refuses_what_the_table_refuses(repo, old, says, capsys):
    f = _put(repo, old)
    before = f.read_bytes()
    assert main(["reactivate", "1", "--reason", "r"]) == 1
    assert says in capsys.readouterr().out
    assert f.read_bytes() == before


def _signing_on(repo):
    (repo / ".scars" / "config.json").write_text(
        json.dumps({"org": "org-id", "signed_from": 1}))


@pytest.mark.parametrize("act", ["missing", "stale"])
def test_reactivate_names_resign_when_the_act_needs_a_new_signature(repo, act, capsys):
    _signing_on(repo)
    f = _put(repo, "challenged",
             **({"promotion_act": _act("uOTHER")} if act == "stale" else {}))
    assert main(["reactivate", "1", "--reason", "r"]) == 0
    assert read_scar(f).status == "active"
    out = capsys.readouterr().out
    assert "run scar resign --id 1" in out


def test_reactivate_keeps_a_matching_act_and_asks_for_nothing(repo, capsys):
    _signing_on(repo)
    scar = _scar("challenged", 1, path_anchors=[LIVE])
    scar.promotion_act = _act(record_hash(scar))
    f = repo / ".scars" / "0001-s1.fence.md"
    f.write_text(scar.to_text(), encoding="utf-8")
    assert main(["reactivate", "1", "--reason", "r"]) == 0
    after = read_scar(f)
    assert after.status == "active" and after.promotion_act == scar.promotion_act
    assert "resign" not in capsys.readouterr().out


# --- the messages name the command (#442) ---------------------------------------

def test_challenge_says_how_to_resolve(repo, capsys):
    _put(repo, "active")
    assert main(["challenge", "1", "--reason", "r"]) == 0
    out = capsys.readouterr().out
    assert "scar reactivate 1" in out and "scar archive 1" in out
    assert "re-validating" not in out


def test_lint_hint_for_live_anchors_names_reactivate(repo, capsys):
    _put(repo, "orphaned")
    main(["lint"])
    out = capsys.readouterr().out
    assert "scar #1 is marked orphaned but its anchors live again" in out
    assert "scar reactivate 1" in out
    assert "challenge/archive note" not in out


def test_lint_hint_and_reactivate_agree_on_a_self_matching_pattern(repo, capsys):
    """The only file the pattern matches is the scar itself. Orphan detection
    does not let a scar vouch for itself, so neither may the hint that says its
    anchors live again: reactivate would refuse what the hint suggested."""
    f = _put(repo, "orphaned", DEAD, path_anchors=[], pattern_anchors=["ONLY_IN_SCAR_42"])
    f.write_text(f.read_text() + "\nONLY_IN_SCAR_42\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    main(["lint"])
    assert "marked orphaned but its anchors live again" not in capsys.readouterr().out
    assert main(["reactivate", "1", "--reason", "r"]) == 1
    assert "still dead" in capsys.readouterr().out




def test_lifecycle_unchanged_by_amendment():
    """#528: amending is not a lifecycle move. The amendment FILE has a status
    of its own (older CLIs refuse it); it can only be archived, never active."""
    assert {s: p.moves for s, p in LIFECYCLE.items()} == {
        "candidate": ("active", "archived"),
        "amendment": ("archived",),
        "active": ("challenged", "archived", "orphaned"),
        "challenged": ("active", "archived", "orphaned"),
        "archived": (),
        "orphaned": ("active", "challenged", "archived"),
        "template": (),
    }
