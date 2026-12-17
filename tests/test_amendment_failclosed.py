"""A malformed amendment fails closed on the RELEASED frontmatter reader (#528).

The reader is main's (0.39.0), warts included: an empty `key:` reads the next
line as its value. Amendments add no workaround for that. These tests pin that,
for every malformed shape, the file is a lint error, `scar promote` refuses it
and writes nothing, it never becomes a new numbered scar, and it never fires.
"""

import pytest

from scar.model import parse_scar_text, policy

from test_amendment import ACTIVE, run, snapshot, tty
from scar.store import ScarStore, init_scars
from scar.record import amendable_hash

BASE_VALUE = "u" + "A" * 46

TAIL = ('type: deadend\ntitle: Tried X, failed harder\nseverity: medium\nconfidence: 0.7\n'
        'created: 2026-06-11\nauthors: ["claude-code"]\nanchors:\n  - path: src/\n')


def _file(head: str, status: str = "amendment") -> str:
    return f"---\n{head}{TAIL}status: {status}\n---\n\nWhy X failed, in more detail.\n"


CASES = {
    # main's reader swallows the next line: amends reads "amends_base: u..."
    "amends empty then amends_base": lambda b: _file(f"amends:\namends_base: {b}\n"),
    # base reads the next key line, so it fails the base format
    "amends_base empty then a key": lambda b: _file("amends: 3\namends_base:\n"),
    "amends_base empty last before tail": lambda b: _file("amends: 3\namends_base:\n  \n"),
    "amends written twice": lambda b: _file(f"amends: 3\namends: 3\namends_base: {b}\n"),
    "amends not a number": lambda b: _file(f"amends: abc\namends_base: {b}\n"),
    "amends_base only": lambda b: _file(f"amends_base: {b}\n"),
    "status amendment without amends": lambda b: _file(""),
    "candidate with amends keys": lambda b: _file(f"amends: 3\namends_base: {b}\n", "candidate"),
    "candidate with an empty amends": lambda b: _file("amends:\n", "candidate"),
    "candidate with amends_base only": lambda b: _file(f"amends_base: {b}\n", "candidate"),
}


@pytest.fixture
def world(tmp_path):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    scars = tmp_path / ".scars"
    target = scars / "0003-tried-x.deadend.md"
    target.write_text(ACTIVE.format(status="active"))
    base = amendable_hash(parse_scar_text(target.read_text()))
    return ScarStore.discover(tmp_path), base, scars / "candidates"


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_malformed_amendment_fails_scar_lint(case, world, monkeypatch):
    store, base, cands = world
    (cands / "amend-3-tried-x.md").write_text(CASES[case](base))
    assert run(store, monkeypatch, "lint") == 1


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_malformed_amendment_never_fires(case, world):
    _, base, _ = world
    assert not policy(parse_scar_text(CASES[case](base)).status).fires


@pytest.mark.parametrize("case", sorted(CASES))
def test_promote_refuses_a_malformed_amendment_and_writes_nothing(case, world, monkeypatch):
    store, base, cands = world
    cand = cands / "amend-3-tried-x.md"
    cand.write_text(CASES[case](base))
    tty(monkeypatch)
    before = snapshot(store)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 1
    assert snapshot(store) == before
    assert sorted(p.name for p in store.root.joinpath(".scars").glob("0*.md")) == [
        "0003-tried-x.deadend.md"], "promoted as a new scar"


def test_an_amendment_value_on_a_continuation_line_is_read_as_the_reader_reads_it(world, monkeypatch):
    """Not a malformed file: the released reader reads a value on the next,
    deeper-indented line (`amends:` then `  3`) as the value, for every key. The
    file is a well-formed amendment of scar 3. What matters here is the
    invariant: it is promoted as an amendment, never as a new scar."""
    store, base, cands = world
    cand = cands / "amend-3-tried-x.md"
    cand.write_text(_file(f"amends:\n  3\namends_base: {base}\n"))
    assert parse_scar_text(cand.read_text()).amends == 3
    tty(monkeypatch)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 0
    assert sorted(p.name for p in store.root.joinpath(".scars").glob("0*.md")) == [
        "0003-tried-x.deadend.md"]
