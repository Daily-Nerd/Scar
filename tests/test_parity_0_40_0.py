"""Parity of the frontmatter reader with the released 0.40.0 (#532).

The snapshot was produced by the PyPI wheel, never by this checkout (see
tests/parity/snapshot.py). Every observable aspect of every corpus case must
equal the snapshot unless an allow-list entry names the diff and a reason.
"""
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parity import allow, compare, snapshot  # noqa: E402

corpus = snapshot.sibling("corpus")
observe = snapshot.sibling("observe")
SNAPSHOT = Path(__file__).resolve().parent / "parity" / "snapshot-0.40.0.jsonl"


@pytest.fixture(scope="module")
def loaded():
    return snapshot.decode_snapshot(SNAPSHOT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cases():
    return corpus.build_cases()


@pytest.fixture(scope="module")
def current(cases, loaded):
    with tempfile.TemporaryDirectory() as tmp:
        return observe.observe_all(cases, loaded["header"]["fields"], Path(tmp))


def test_corpus_is_deterministic(cases):
    again = corpus.build_cases()
    assert [tuple(c) for c in cases] == [tuple(c) for c in again]
    ids = [c.case_id for c in cases]
    assert len(ids) == len(set(ids))
    texts = [c.text for c in cases]
    assert len(texts) == len(set(texts)), "corpus is not deduped"
    assert all("\r" not in t for t in texts), "corpus holds untranslated newlines"
    assert all(c.cls.split(":", 1)[0] in ("preserve", "change") for c in cases)
    assert "base" in ids


def test_numeric_field_with_non_numeric_text_is_never_preserve(cases):
    """#532 finding 6: the labeler, not the case, decides. `id:` over `CONT`
    is a malformed number whatever the indentation."""
    assert corpus.numeric_text_is_bad("id:\n    CONT\n")
    assert corpus.numeric_text_is_bad("confidence:\u00a0high\n")
    assert corpus.numeric_text_is_bad("expires:\n  review_after_firings: -1\n")
    assert not corpus.numeric_text_is_bad("id: 7\nconfidence: 0.8\n")
    assert not corpus.numeric_text_is_bad("confidence:\n  0.5\n")  # numeric continuation
    assert not corpus.numeric_text_is_bad("id:\nstatus: active\n")  # empty, not malformed
    assert not corpus.numeric_text_is_bad("id: # x\n")  # comment_only, another class
    bad = [c.case_id for c in cases
           if c.cls.startswith("preserve:") and corpus.numeric_text_is_bad(c.text)]
    assert bad == []
    assert any(c.case_id == "id:empty:c_sp4" and c.cls == "change:bad_number" for c in cases)


def test_rewrite_rule_exception_may_become_a_refusal():
    ok = compare.rewrite_outcome_ok
    assert ok("ok:abc", "ok:abc")
    assert ok("EXC:UnrecordedRewrite", "EXC:UnreadableValue")  # exception -> refusal
    assert ok("EXC:UnreadableValue", "EXC:UnreadableValue")
    assert not ok("EXC:UnrecordedRewrite", "ok:abc")  # exception -> ok
    assert not ok("ok:abc", "EXC:UnreadableValue")  # ok -> refusal
    assert not ok("EXC:UnrecordedRewrite", "EXC:OSError")  # another exception
    assert not ok("ok:abc", "ok:def")


def test_snapshot_not_stale(cases, loaded):
    assert compare.stale(cases, loaded) == [], "snapshot stale"


def test_parity_against_release_snapshot(cases, loaded, current):
    diffs = compare.diff(cases, loaded, current)
    assert compare.check(diffs, allow.ALLOW, cases) == []


def test_preserve_classes_have_zero_diffs(cases, loaded, current):
    diffs = compare.diff(cases, loaded, current)
    classes = {c.case_id: c.cls for c in cases}
    bad = [d for d in diffs if classes[d.case_id].startswith("preserve:")]
    assert bad == []


def test_allow_list_rules_enforced(cases, loaded, current):
    diffs = compare.diff(cases, loaded, current)
    assert compare.check(diffs, allow.ALLOW, cases) == []
    # an entry that matches nothing is unused
    unused = compare.check(diffs, [("change:*", "no_such_aspect", "fake")], cases)
    assert any("unused" in p for p in unused)
    # an entry that could match a preserve class is refused
    on_preserve = compare.check(diffs, [("preserve:continuation", "fires", "fake")], cases)
    assert any("preserve" in p for p in on_preserve)
    on_glob = compare.check(diffs, [("*", "fires", "fake")], cases)
    assert any("preserve" in p for p in on_glob)
    # a diff nobody allowed is reported
    fake = [compare.Diff("base", "fires", True, False)]
    assert any("not allowed" in p for p in compare.check(fake, [], cases))
    # a matching entry on a change class is accepted
    change_id = next(c.case_id for c in cases if c.cls.startswith("change:"))
    cls = next(c.cls for c in cases if c.case_id == change_id)
    ok = compare.check([compare.Diff(change_id, "fires", True, False)],
                       [(cls, "fires", "why")], cases)
    assert ok == []


def test_harness_catches_a_changed_reader(cases, loaded, monkeypatch):
    """Teeth: alter one reader field and the parity check must report it."""
    from scar import model

    real = model._Reader.scalar

    def mutated(self, key, *args, **kwargs):
        if key == "severity":
            return "low"
        return real(self, key, *args, **kwargs)

    monkeypatch.setattr(model._Reader, "scalar", mutated)
    subset = [c for c in cases if c.cls.startswith("preserve:")][:25]
    with tempfile.TemporaryDirectory() as tmp:
        got = observe.observe_all(subset, loaded["header"]["fields"], Path(tmp))
    diffs = compare.diff(subset, loaded, got)
    assert diffs, "the harness did not notice a changed reader"
    assert any(d.aspect == "parsed" for d in diffs)
    assert compare.check(diffs, [], subset), "unallowed diffs must fail the check"
