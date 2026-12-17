"""Amendment candidates (#528): the gate, the merge, the flow."""

import pytest

from scar.model import parse_scar_text
from scar.record import amendable_hash
from scar.store import ScarStore, init_scars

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
