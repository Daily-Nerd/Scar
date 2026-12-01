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
from scar.model import STATUSES, Scar
from scar.record import record_hash
from scar.signedpromote import SignedPromoteError, check_signable_status, resign_target
from scar.store import ScarStore, init_scars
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


def test_resign_hint_names_resign_for_active_only():
    for kind, make in ACT_KINDS.items():
        (finding,) = _act_errors(make("active"))
        assert "run scar resign --id 1" in finding.message, kind


@pytest.mark.parametrize("kind", sorted(ACT_KINDS))
def test_lint_judges_the_act_of_an_archived_scar(kind):
    (finding,) = _act_errors(ACT_KINDS[kind]("archived"))
    assert finding.level == "error"


@pytest.mark.parametrize("status", ["challenged", "orphaned", "archived"])
def test_no_resign_hint_outside_active(status):
    for kind, make in ACT_KINDS.items():
        (finding,) = _act_errors(make(status))
        assert "scar resign" not in finding.message, (kind, status)


@pytest.mark.parametrize("status", ["candidate", "template"])
def test_lint_judges_a_stale_or_unreadable_act_whatever_the_status(status):
    for kind in ("act-unreadable", "act-stale"):
        assert len(_act_errors(ACT_KINDS[kind](status))) == 1, kind
    missing = _act_errors(ACT_KINDS["act-missing"](status))
    assert len(missing) == (0 if status == "candidate" else 1)
