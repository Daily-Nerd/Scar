"""`scar check --overlap` matches a directory against the scars anchored inside it (#535).

The predicate is the one `scar brief` already used inline, lifted into match.py.
Both directions, the misses (scar #20), and the hot path left alone.
"""

import json

import pytest

from scar import match
from scar.cli import main
from scar.store import ScarStore
from test_root_characterization import _scar, _store


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = _store(tmp_path / "R", [
        (1, "Equal", ["src"]),
        (2, "Inside", ["src/a.py"]),
        (3, "Elsewhere", ["docs/guide.md"]),
        (4, "Sibling", ["srcx/a.py"]),
    ])
    monkeypatch.chdir(root)
    return root


def run(capsys, *argv):
    rc = main(["check", *argv, "--json"])
    return rc, json.loads(capsys.readouterr().out)


def titles(data):
    return sorted(s["title"] for s in data["scars"])


def test_equal_inside_ancestor(repo, capsys):
    _, data = run(capsys, "src", "--overlap")
    assert titles(data) == ["Equal", "Inside"]            # equal + inside
    _, data = run(capsys, "src/a.py", "--overlap")
    assert titles(data) == ["Equal", "Inside"]            # ancestor anchor


def test_boundary_miss(repo, capsys):
    _, data = run(capsys, "src", "--overlap")
    assert "Sibling" not in titles(data)
    _, data = run(capsys, "nothing/here", "--overlap")
    assert titles(data) == []


def test_dot_hits_all(repo, capsys):
    _, data = run(capsys, ".", "--overlap")
    assert titles(data) == ["Elsewhere", "Equal", "Inside", "Sibling"]


def test_plain_check_does_not_overlap(repo, capsys):
    _, data = run(capsys, "src")
    assert titles(data) == ["Equal"]


def test_superset_of_plain_check(repo, capsys):
    for q in ("src", "src/a.py", "docs/guide.md", "srcx/a.py", "."):
        _, plain = run(capsys, q)
        _, over = run(capsys, q, "--overlap")
        assert set(titles(plain)) <= set(titles(over)), q


def test_status_set_matches_check(repo, capsys):
    (repo / ".scars" / "0005-s5.deadend.md").write_text(
        _scar(5, "Archived", ["src/"]).replace("status: active", "status: archived"))
    (repo / ".scars" / "0006-s6.deadend.md").write_text(
        _scar(6, "Challenged", ["src/"]).replace("status: active", "status: challenged"))
    _, plain = run(capsys, "src/a.py")
    _, over = run(capsys, "src/a.py", "--overlap")
    assert "Archived" not in titles(over) and "Challenged" in titles(over)
    assert set(titles(plain)) <= set(titles(over))


def test_overlap_diff_refused(repo, capsys):
    rc, data = run(capsys, "--overlap", "--diff", "+++ b/src/x.py\n+x")
    assert rc == 1
    assert data == {"error": "--overlap works on path arguments, not --diff"}


def test_overlap_without_path_refused(repo, capsys):
    rc, data = run(capsys, "--overlap")
    assert rc == 1 and "error" in data


def test_top_k_default_unlimited(tmp_path, monkeypatch, capsys):
    root = _store(tmp_path / "M", [(i, f"S{i}", [f"src/f{i}.py"]) for i in range(1, 15)])
    monkeypatch.chdir(root)
    _, data = run(capsys, "src", "--overlap")
    assert len(data["scars"]) == 14
    _, data = run(capsys, "src")   # plain check: boundary-prefix only, anchors are files
    assert len(data["scars"]) <= 10


def test_top_k_explicit(tmp_path, monkeypatch, capsys):
    root = _store(tmp_path / "M", [(i, f"S{i}", [f"src/f{i}.py"]) for i in range(1, 15)])
    monkeypatch.chdir(root)
    _, data = run(capsys, "src", "--overlap", "--top-k", "3")
    assert len(data["scars"]) == 3


def test_overlap_under_root(repo, capsys, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)
    rc = main(["--root", str(repo), "check", "src", "--overlap", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and titles(data) == ["Equal", "Inside"]


def test_default_matcher_unchanged(repo):
    store = ScarStore.discover(repo)
    plain = match.rank_matches_for_paths(store, ["src"], "")
    assert [m.scar.title for m in plain] == ["Equal"]
    over = match.rank_matches_for_paths(store, ["src"], "", overlap=True)
    assert sorted(m.scar.title for m in over) == ["Equal", "Inside"]


def test_predicate_directions():
    f = match._path_anchor_overlaps
    assert f("src", "src") and f("src/a.py", "src") and f("src", "src/a.py")
    assert f("anything", ".") and f("anything", "")
    assert f("src/a.py", "src/")
    assert not f("srcx/a.py", "src") and not f("docs/x", "src")
