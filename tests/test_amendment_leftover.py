"""A written amendment is a done amendment (#528): when its candidate cannot be
removed afterwards, the report says the scar changed and names the leftover."""
import os
import stat

import pytest


from test_amendment import cands, new_candidate, run, tty
from test_amendment import world as amend_world  # noqa: F401  (fixture)


@pytest.fixture
def world(request):
    return request.getfixturevalue("amend_world")


@pytest.fixture
def locked(world):
    store = world[0]
    yield store
    store.candidates_dir.chmod(0o755)


def _lock(store):
    store.candidates_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)
    if os.access(store.candidates_dir, os.W_OK):
        pytest.skip("directory permissions are not enforced here")


def test_a_leftover_candidate_does_not_hide_the_written_scar(world, locked, monkeypatch, capsys):
    store, target, base, put = world
    cand = put()
    tty(monkeypatch)
    _lock(store)
    assert run(store, monkeypatch, "promote", cand.name, "--yes", "--reviewer", "k") == 1
    out = capsys.readouterr().out
    assert "harder" in target.read_text()
    assert "amended scar 3" in out
    assert "not removed" in out and f"rm .scars/candidates/{cand.name}" in out


def test_a_batch_counts_the_amendment_that_was_written(world, locked, monkeypatch, capsys):
    store, target, base, put = world
    cand = put()
    other = new_candidate(store, "normal-cand.md")
    tty(monkeypatch)
    _lock(store)
    assert run(store, monkeypatch, "promote", cand.name, other.name, "--yes",
               "--reviewer", "k") == 1
    out = capsys.readouterr().out
    assert "harder" in target.read_text()
    assert "promoted 1 of 2" in out and "promoted 0 of 2" not in out
    assert other.name in cands(store)
