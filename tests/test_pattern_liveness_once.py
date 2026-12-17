"""A pattern anchor is judged once per run (#529).

Liveness of (pattern, excluded self path) is one fact for the whole run, so it
is decided in one place, on the RepoContext, and every pass reads that answer.
"""

from __future__ import annotations

from collections import Counter

from scar import orphan
from scar.orphan import RepoContext, _pattern_anchor_live, detect_orphans, detect_partial_rot
from scar.store import ScarStore

from test_orphan import _make_store, _scar


def _spy(monkeypatch) -> Counter:
    calls: Counter = Counter()
    real = orphan._pattern_anchor_matches

    def spy(pattern, text, *a, **kw):
        calls[pattern] += 1
        return real(pattern, text, *a, **kw)

    monkeypatch.setattr(orphan, "_pattern_anchor_matches", spy)
    return calls


def _ctx() -> RepoContext:
    return RepoContext(
        tracked_paths=["src/a.py", "src/b.py"],
        file_contents={"src/a.py": "def alpha(): pass\n",
                       "src/b.py": "x = 1\n"},
    )


def test_same_key_is_scanned_once(monkeypatch):
    calls = _spy(monkeypatch)
    ctx = _ctx()
    assert _pattern_anchor_live("alpha", ctx, exclude_path=None)
    first = calls["alpha"]
    assert first > 0
    assert _pattern_anchor_live("alpha", ctx, exclude_path=None)
    assert calls["alpha"] == first


def test_dead_answer_is_remembered_too(monkeypatch):
    calls = _spy(monkeypatch)
    ctx = _ctx()
    assert not _pattern_anchor_live("nowhere", ctx, exclude_path=None)
    first = calls["nowhere"]
    assert not _pattern_anchor_live("nowhere", ctx, exclude_path=None)
    assert calls["nowhere"] == first


def test_self_exclusion_stays_per_key():
    ctx = RepoContext(tracked_paths=["a.md", "b.md"],
                      file_contents={"a.md": "quoted_pattern", "b.md": "other"})
    assert _pattern_anchor_live("quoted_pattern", ctx, exclude_path=None)
    assert not _pattern_anchor_live("quoted_pattern", ctx, exclude_path="a.md")
    assert _pattern_anchor_live("quoted_pattern", ctx, exclude_path="b.md")


def test_invalid_regex_is_dead_and_stable():
    ctx = _ctx()
    assert not _pattern_anchor_live("(unclosed", ctx, exclude_path=None)
    assert not _pattern_anchor_live("(unclosed", ctx, exclude_path=None)


def test_match_only_beyond_64kib_is_live():
    body = ("x" * 70_000) + "\nneedle_far_away\n"
    ctx = RepoContext(tracked_paths=["big.py"], file_contents={"big.py": body})
    assert _pattern_anchor_live("needle_far_away", ctx, exclude_path=None)


def test_orphan_and_partial_rot_passes_share_the_answers(tmp_path, monkeypatch):
    store = _make_store(tmp_path, {
        "0001-a.md": _scar(id=1, path_anchors=["src/gone/"],
                           pattern_anchors=["alpha|ghostbranch"]),
        "0002-b.md": _scar(id=2, pattern_anchors=["alpha|ghostbranch"]),
    })
    ctx = _ctx()
    calls = _spy(monkeypatch)
    detect_orphans(store, ctx)
    after_orphans = dict(calls)
    detect_partial_rot(store, ctx)
    # The partial-rot pass asks the same whole patterns again and must not
    # rescan them. It may add only the top-level branches it has not judged.
    for pat in ("alpha|ghostbranch",):
        assert calls[pat] == after_orphans[pat]
    # Branch liveness lands in the same table: asking again costs nothing.
    snapshot = dict(calls)
    detect_partial_rot(store, ctx)
    assert dict(calls) == snapshot


def test_branch_deadness_unchanged(tmp_path):
    store = _make_store(tmp_path, {
        "0001-a.md": _scar(id=1, path_anchors=["src/"],
                           pattern_anchors=["alpha|ghostbranch"]),
    })
    findings = detect_partial_rot(store, _ctx())
    assert len(findings) == 1
    assert findings[0].dead_pattern_branches == ["ghostbranch"]


def test_pattern_compiled_once_per_run(monkeypatch):
    from scar import match
    seen: Counter = Counter()
    real = match.re.compile

    def spy(pat, *a, **kw):
        seen[pat] += 1
        return real(pat, *a, **kw)

    monkeypatch.setattr(match.re, "compile", spy)
    files = {f"f{i}.py": "nothing here\n" for i in range(50)}
    ctx = RepoContext(tracked_paths=list(files), file_contents=files)
    assert not _pattern_anchor_live("zzz_unique_529", ctx, exclude_path=None)
    assert seen["zzz_unique_529"] == 1


def test_table_answers_equal_a_fresh_scan_over_the_repos_own_scars():
    """Equivalence: for every pattern anchor (and alternation branch) in this
    repo's own scars, the recorded answer equals an uncached scan."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    ctx = orphan.build_repo_context(root)
    store = ScarStore(root, root / ".scars")
    checked = 0
    for source, scar in store.parsed():
        self_path = orphan._self_rel(store, source)
        pats = list(scar.pattern_anchors)
        for pat in list(pats):
            pats.extend(orphan._split_top_level_alternation(pat))
        for pat in pats:
            expected = orphan._scan_pattern_live(pat, ctx, self_path)
            assert orphan._pattern_anchor_live(pat, ctx, exclude_path=self_path) is expected
            assert orphan._pattern_anchor_live(pat, ctx, exclude_path=self_path) is expected
            checked += 1
    assert checked > 0
