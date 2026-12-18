"""Parity of the frontmatter reader with the released 0.40.0 (#532).

The snapshot was produced by the PyPI wheel, never by this checkout (see
tests/parity/snapshot.py). Every observable aspect of every corpus case must
equal the snapshot unless an allow-list entry names the diff and a reason.
"""
import json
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


def test_corpus_labels_do_not_come_from_the_reader(cases, loaded):
    """The corpus is stdlib only and never imports `scar`, so no label can be
    computed by the code under test; every case carries the fields it aims at."""
    import re

    src = (Path(__file__).resolve().parent / "parity" / "corpus.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+scar\b", src, re.MULTILINE)
    fields = set(loaded["header"]["fields"])
    for c in cases:
        if c.cls.startswith("change:"):
            assert c.targets and set(c.targets) <= fields | {corpus.LINT_ANCHOR_KINDS}, c.case_id
        else:
            assert c.targets == (), c.case_id


def test_number_field_with_text_that_is_not_a_number_is_never_preserve(cases):
    """#532 finding 6: a number key over `CONT` or `high` is a malformed number
    whatever the indentation, a rule of the corpus and not of the reader."""
    by_id = {c.case_id: c for c in cases}
    for name in corpus.NUMERIC:
        assert by_id[f"{name}:empty:c_sp4"].cls == "change:bad_number"
        assert by_id[f"{name}:nbspv:c_none"].cls == "change:bad_number"
        assert by_id[f"{name}:empty:c_none"].cls == "change:empty_key"
        assert by_id[f"{name}:valplus_sp4"].cls == "preserve:valplus"
    assert by_id["confidence_empty_then_deeper"].cls == "preserve:continuation"  # `0.5`


def test_continuation_table_is_total_and_hand_written(cases):
    for kind in ("c0", "d2", "i2"):
        for cn in ("c_none", "c_sp4", "c_sp1", "c_sp2", "c_tab", "c_mixed",
                   "c_blank_sp4", "c_blank_ws", "c_same"):
            assert corpus.CONT_OUTCOME[(kind, cn)] in ("empty", "continuation")
    # the rule, spot-checked against YAML: deeper than the key line, tab = 8
    assert corpus.CONT_OUTCOME[("c0", "c_sp1")] == "continuation"
    assert corpus.CONT_OUTCOME[("d2", "c_sp2")] == "empty"
    assert corpus.CONT_OUTCOME[("d2", "c_tab")] == "continuation"
    assert corpus.CONT_OUTCOME[("c0", "c_same")] == "empty"


def test_comment_strip_set_is_what_the_release_did(cases, loaded):
    """STRIPS_COMMENT is a fact about 0.40.0, re-derived here from the snapshot:
    a key whose `value  # x` case has no `# x` left in what it read strips the
    note; title, pattern and command keep it."""
    derived = {n for n, _ in corpus.BASE if n not in corpus.CONTAINERS
               and "# x" not in json.dumps(loaded["cases"][f"{n}:trail_cmt"]["parsed"])}
    assert derived == set(corpus.STRIPS_COMMENT), sorted(derived ^ set(corpus.STRIPS_COMMENT))
    assert {"title", "pattern", "command"}.isdisjoint(derived)
    # `key: # x` is empty only for a scalar that strips the note and reads a leading `#` as a
    # comment (owner ruling); violation, revives_if and condition keep it as data, as released
    for n in corpus.COMMENT_IS_DATA:
        assert "# x" in json.dumps(loaded["cases"][f"{n}:comment:c_none"]["parsed"])
    for n in derived - set(corpus.LIST_NAMES) - set(corpus.COMMENT_IS_DATA):
        assert corpus.comment_only_class(n) == "change:comment_only"
    for n in ("title", "pattern", "command") + corpus.LIST_NAMES + corpus.COMMENT_IS_DATA:
        assert corpus.comment_only_class(n) == "preserve:comment_data"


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


def test_fail_closed_invariants_hold_for_every_case(cases, loaded, current):
    """Whatever a case's class or allow entry says: an unreadable field a person
    vouched for never fires and is listed as blocked, and nothing fires that did
    not fire in 0.40.0 (compare.invariant_problems)."""
    assert compare.invariant_problems(cases, loaded, current) == []


def test_every_change_case_actually_differs_from_the_release(cases, loaded, current):
    """A `change:*` case is a promise that the branch reads it differently. If
    the fix is reverted the case reads as 0.40.0 again, the diff list loses it
    and every other test here stays green: so each one must show a diff, and on
    an aspect its own construction can explain (a rewrite-only change carries
    the content-rule label, anything else is judged by its target fields)."""
    diffs = compare.diff(cases, loaded, current)
    by_case: dict = {}
    for d in diffs:
        by_case.setdefault(d.case_id, []).append(d)
    silent = [c.case_id for c in cases if c.cls.startswith("change:") and c.case_id not in by_case]
    assert silent == [], f"{len(silent)} change cases read exactly as 0.40.0: {silent[:8]}"


def test_preserve_classes_have_zero_diffs(cases, loaded, current):
    """A preserve class reads, lints, fires and hashes exactly as 0.40.0. The one
    exception is a rewrite that used to succeed with an unreadable value dropped
    (owner ruling): it is labeled by a content rule, never by hand, and only on
    the `rewrite` aspect."""
    diffs = compare.diff(cases, loaded, current)
    classes = {c.case_id: c.cls for c in cases}
    bad = [d for d in diffs if classes[d.case_id].startswith("preserve:")
           and not (d.aspect in ("rewrite", "roundtrip")
                    and d.label in (corpus.DROPPED_ON_REWRITE, corpus.REQUIRED_MISSING,
                                    corpus.WRITER_NOT_INVERSE))]
    assert bad == []


def test_dropped_on_rewrite_is_a_content_rule():
    rule = corpus.dropped_on_rewrite
    ok, boom = "ok:abc", "EXC:UnrecordedRewrite"
    assert rule({"parsed": {"unreadable_fields": ["authors"]}, "rewrite": ok})
    assert rule({"parsed": {"unreadable_fields": ["evidence", "amends"]}, "rewrite": ok})
    assert not rule({"parsed": {"unreadable_fields": ["authors"]}, "rewrite": boom})
    assert not rule({"parsed": {}, "rewrite": ok})  # readable
    assert not rule({"parsed": {"unreadable_fields": ["amends"]}, "rewrite": ok})  # raw (#528)
    assert not rule({"parsed": {"unreadable_fields": ["amends_duplicate"]}, "rewrite": ok})
    assert not rule({"parsed": "ParseError", "rewrite": ok})


def test_dropped_on_rewrite_label_follows_the_snapshot_not_a_case_list(cases, loaded, current):
    """The label lands exactly on rewrite diffs of cases whose 0.40.0 observation
    matches the rule, on no other aspect, and (with the writer) on every
    authors case that used to be rewritten."""
    diffs = compare.diff(cases, loaded, current)
    labeled = {d.case_id for d in diffs if d.label == corpus.DROPPED_ON_REWRITE}
    assert all(d.aspect in ("rewrite", "roundtrip") for d in diffs if d.label)
    assert labeled == {d.case_id for d in diffs if d.aspect == "rewrite"
                       and corpus.dropped_on_rewrite(loaded["cases"][d.case_id])}
    for case_id in labeled:
        assert loaded["cases"][case_id]["rewrite"].startswith("ok:")
    authors = []
    for c in cases:
        parsed = loaded["cases"][c.case_id]["parsed"]
        if isinstance(parsed, dict) and "authors" in parsed.get("unreadable_fields", []):
            authors.append(c.case_id)
    assert authors and set(authors) <= labeled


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


@pytest.fixture(scope="module")
def baseline(cases, loaded, current):
    return compare.check(compare.diff(cases, loaded, current), allow.ALLOW, cases)


def _problems_with(cases, loaded, patch=None):
    """compare.check over the whole corpus, optionally with `patch(model)` applied."""
    from scar import model

    real = model.parse_scar_text
    try:
        if patch is not None:
            model.parse_scar_text = patch(real)
        with tempfile.TemporaryDirectory() as tmp:
            got = observe.observe_all(cases, loaded["header"]["fields"], Path(tmp))
    finally:
        model.parse_scar_text = real
    return compare.check(compare.diff(cases, loaded, got), allow.ALLOW, cases)


def test_teeth_dropping_a_list_item_when_a_field_is_unreadable_fails(cases, loaded, baseline):
    """The reviewer's injected regression: whenever any field is unreadable, the
    last item of every list is dropped. Every class involved is allow-listed for
    `parsed`, so only the per-case target scope can see it."""
    def patch(real):
        def parse(text):
            scar = real(text)
            if scar.unreadable_fields:
                for name in ("path_anchors", "pattern_anchors", "symbol_anchors",
                             "command_anchors", "evidence"):
                    if getattr(scar, name):
                        setattr(scar, name, getattr(scar, name)[:-1])
            return scar
        return parse

    base = set(baseline)
    injected = [p for p in _problems_with(cases, loaded, patch) if p not in base]
    assert injected, "the harness did not notice a dropped list item"
    assert any("outside targets" in p for p in injected), injected[:3]


def test_teeth_a_wrong_field_changing_inside_a_change_case_fails(cases, loaded, baseline):
    """A change case may change only its own target. Make another field change
    whenever something is unreadable: the case's class allows `parsed` diffs, so
    only the scope check can fail it."""
    def patch(real):
        def parse(text):
            scar = real(text)
            if scar.unreadable_fields:
                scar.revives_if = "injected"
                scar.confidence = 0.99
            return scar
        return parse

    base = set(baseline)
    injected = [p for p in _problems_with(cases, loaded, patch) if p not in base]
    assert any("outside targets" in p and "confidence" in p for p in injected), injected[:3]


def test_a_change_case_cannot_hold_a_default_or_the_next_line(cases, loaded, baseline):
    """An unreadable plain-text field holds the empty value: a reader that fills
    it with a default fails even though the class allows a `parsed` diff."""
    def patch(real):
        def parse(text):
            scar = real(text)
            if "severity" in scar.unreadable_fields:
                scar.severity = "medium"
            return scar
        return parse

    base = set(baseline)
    injected = [p for p in _problems_with(cases, loaded, patch) if p not in base]
    assert any("severity unreadable but holds" in p for p in injected), injected[:3]
