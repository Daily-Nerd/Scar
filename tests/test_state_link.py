"""``~/.scar/state`` is a symlink to the folder that already holds the state (#538).

Phased move, nothing is copied or renamed: the bytes stay in
``~/.claude/scar-state`` for every version, so an older CLI and a newer one write
the same files. These tests pin the link, every reason it cannot be made, the
steady-state cost, and the concurrency promise (no row lost, writers never retry).

HOME is a temp dir in every test; the real ~/.scar and ~/.claude are never read.
"""

import json
import multiprocessing as mp
import os
import random
import stat
import time
from pathlib import Path

import pytest

from scar import state


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    return h


def _new(h):
    return h / ".scar" / "state"


def _legacy(h):
    return h / ".claude" / "scar-state"


def test_resolve_creates_the_legacy_folder_and_a_link_to_it(home):
    res = state.resolve()
    assert res.status is state.Status.LINKED
    assert res.path == _new(home)
    assert _legacy(home).is_dir() and not _legacy(home).is_symlink()
    assert os.readlink(_new(home)) == str(_legacy(home))


def test_state_dir_writes_land_in_the_legacy_folder(home):
    (state.state_dir() / "firing-log.jsonl").write_text("{}\n")
    assert (_legacy(home) / "firing-log.jsonl").read_text() == "{}\n"


def test_the_link_is_made_by_replacing_a_temp_link_never_in_place(home, monkeypatch):
    """No instant where ~/.scar/state is missing or partial: the link is built
    under another name inside ~/.scar, then renamed over the final name."""
    real_symlink, real_replace = os.symlink, os.replace
    seen = {}

    def symlink(src, dst, *a, **k):
        assert Path(dst) != _new(home), "link created in place"
        seen["tmp"] = Path(dst)
        return real_symlink(src, dst, *a, **k)

    def replace(src, dst):
        assert Path(src) == seen["tmp"] and Path(dst) == _new(home)
        assert os.path.islink(src) and os.readlink(src) == str(_legacy(home))
        assert not os.path.lexists(dst)
        seen["replaced"] = True
        return real_replace(src, dst)

    monkeypatch.setattr(os, "symlink", symlink)
    monkeypatch.setattr(os, "replace", replace)
    assert state.resolve().status is state.Status.LINKED
    assert seen["replaced"]
    assert sorted(p.name for p in (home / ".scar").iterdir()) == ["state"]


def test_an_existing_correct_link_is_accepted_as_is(home):
    _legacy(home).mkdir(parents=True)
    (home / ".scar").mkdir()
    os.symlink(_legacy(home), _new(home))
    assert state.resolve().status is state.Status.LINKED


def test_steady_state_is_one_lstat_and_one_readlink_and_writes_nothing(home, monkeypatch):
    state.resolve()  # first run builds the link
    calls = {"lstat": 0, "readlink": 0}
    real_lstat, real_readlink = os.lstat, os.readlink

    def lstat(*a, **k):
        calls["lstat"] += 1
        return real_lstat(*a, **k)

    def readlink(*a, **k):
        calls["readlink"] += 1
        return real_readlink(*a, **k)

    def forbidden(*a, **k):
        raise AssertionError("steady state touched the filesystem beyond lstat+readlink")

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "readlink", readlink)
    for name in ("mkdir", "makedirs", "symlink", "replace", "rename", "open", "stat",
                 "scandir", "listdir", "unlink", "remove", "rmdir", "link"):
        monkeypatch.setattr(os, name, forbidden)
    for _ in range(1000):
        assert state.resolve().status is state.Status.LINKED
    assert calls == {"lstat": 1000, "readlink": 1000}


def test_override_makes_no_filesystem_call_and_creates_no_link(home, tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "x"))

    def forbidden(*a, **k):
        raise AssertionError("override touched the filesystem")

    for name in ("lstat", "stat", "mkdir", "symlink", "replace", "readlink"):
        monkeypatch.setattr(os, name, forbidden)
    assert state.resolve().status is state.Status.OVERRIDE
    monkeypatch.undo()
    assert list(home.iterdir()) == []


# --- every way the link cannot be made: legacy folder, nothing split, no raise


def _fell_back(home, status):
    res = state.resolve()
    assert res.status is status
    assert res.path == _legacy(home)
    assert state.state_dir() == _legacy(home)
    assert res.detail
    return res


def test_fallback_when_scar_home_is_a_file(home):
    (home / ".scar").write_text("not a folder")
    _fell_back(home, state.Status.HOME_BLOCKED)
    assert (home / ".scar").read_text() == "not a folder"
    assert _legacy(home).is_dir()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs permission bits")
def test_fallback_when_the_home_is_unwritable(home):
    _legacy(home).mkdir(parents=True)
    home.chmod(0o500)
    try:
        _fell_back(home, state.Status.HOME_BLOCKED)
    finally:
        home.chmod(0o700)
    assert not (home / ".scar").exists()


@pytest.mark.parametrize("exc", [OSError("no symlinks"), NotImplementedError("no symlinks")])
def test_fallback_when_symlinks_are_unsupported(home, monkeypatch, exc):
    def refuse(*a, **k):
        raise exc

    monkeypatch.setattr(os, "symlink", refuse)
    _fell_back(home, state.Status.NO_SYMLINK)
    assert not os.path.lexists(_new(home))
    assert list((home / ".scar").iterdir()) == []


def test_fallback_when_new_is_a_real_directory_and_it_is_left_alone(home):
    _new(home).mkdir(parents=True)
    (_new(home) / "firing-log.jsonl").write_text("keep\n")
    _fell_back(home, state.Status.OCCUPIED)
    assert (_new(home) / "firing-log.jsonl").read_text() == "keep\n"
    assert not os.path.islink(_new(home))


def test_fallback_when_new_is_a_regular_file(home):
    (home / ".scar").mkdir()
    _new(home).write_text("file")
    _fell_back(home, state.Status.OCCUPIED)
    assert _new(home).read_text() == "file"


def test_a_link_pointing_elsewhere_is_never_followed_for_writes(home, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (home / ".scar").mkdir()
    os.symlink(elsewhere, _new(home))
    res = _fell_back(home, state.Status.FOREIGN_LINK)
    assert str(elsewhere) in res.detail
    (state.state_dir() / "firing-log.jsonl").write_text("row\n")
    assert list(elsewhere.iterdir()) == []
    assert os.readlink(_new(home)) == str(elsewhere)
    assert (_legacy(home) / "firing-log.jsonl").read_text() == "row\n"


def test_fallback_when_the_legacy_path_is_a_file(home):
    _legacy(home).parent.mkdir(parents=True)
    _legacy(home).write_text("file")
    res = state.resolve()
    assert res.status is state.Status.LEGACY_BLOCKED
    assert res.path == _legacy(home)
    assert _legacy(home).read_text() == "file"
    assert not os.path.lexists(_new(home))


def test_every_fallback_is_quiet(home, monkeypatch, capsys):
    (home / ".scar").write_text("x")
    state.resolve()
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_nothing_is_moved_or_deleted_by_any_resolution(home):
    _legacy(home).mkdir(parents=True)
    (_legacy(home) / "firing-log.jsonl").write_text("a\nb\n")
    (_legacy(home) / "drafted-s1").write_text("")
    before = {p.name: p.stat().st_ino for p in _legacy(home).iterdir()}
    for _ in range(3):
        state.resolve()
    assert {p.name: p.stat().st_ino for p in _legacy(home).iterdir()} == before
    assert (_new(home) / "firing-log.jsonl").read_text() == "a\nb\n"


def test_the_state_module_has_no_migration_machinery():
    import scar

    assert not (Path(scar.__file__).parent / "state_migration.py").exists()


# --- concurrency: old-style writers, new writers and link makers together -----


def _jitter(seed, tag):
    rng = random.Random(f"{seed}-{tag}")
    return lambda: time.sleep(rng.random() * 0.002)


def _append(path, row_id):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": row_id}) + "\n")


def _old_writer(legacy, wid, n, go, seed):
    """Exactly what 0.40.0 does: mkdir parents, append one row. No retry."""
    pause = _jitter(seed, f"o{wid}")
    go.wait()
    for i in range(n):
        legacy.mkdir(parents=True, exist_ok=True)
        _append(legacy / "firing-log.jsonl", f"old{wid}-{i}")
        pause()


def _new_writer(wid, n, go, seed):
    pause = _jitter(seed, f"n{wid}")
    go.wait()
    for i in range(n):
        d = state.state_dir()
        d.mkdir(parents=True, exist_ok=True)
        _append(d / "firing-log.jsonl", f"new{wid}-{i}")
        pause()


def _resolver(n, go, seed):
    pause = _jitter(seed, "r")
    go.wait()
    for _ in range(n):
        state.resolve()
        pause()


def _observer(new, legacy, go, stop, bad):
    go.wait()
    while not stop.is_set():
        try:
            st = os.lstat(new)
        except FileNotFoundError:
            continue  # not made yet is fine; made-then-gone is checked below
        if not stat.S_ISLNK(st.st_mode) or os.readlink(new) != str(legacy):
            bad.value += 1
        else:
            try:
                os.lstat(new)
            except FileNotFoundError:
                bad.value += 1


@pytest.mark.skipif(os.name == "nt", reason="needs fork")
@pytest.mark.parametrize("seed", range(20))
def test_every_row_lands_exactly_once_while_the_link_is_made(home, seed):
    ctx = mp.get_context("fork")
    go, stop = ctx.Event(), ctx.Event()
    bad = ctx.Value("i", 0)
    per = 25
    legacy, new = _legacy(home), _new(home)
    writers = [ctx.Process(target=_old_writer, args=(legacy, w, per, go, seed)) for w in range(8)]
    writers += [ctx.Process(target=_new_writer, args=(w, per, go, seed)) for w in range(4)]
    writers += [ctx.Process(target=_resolver, args=(per, go, seed)) for _ in range(4)]
    watcher = ctx.Process(target=_observer, args=(new, legacy, go, stop, bad))
    watcher.start()
    for p in writers:
        p.start()
    go.set()
    for p in writers:
        p.join(60)
    stop.set()
    watcher.join(10)
    assert [p.exitcode for p in writers] == [0] * 16  # nobody raised, nobody retried
    assert state.resolve().status is state.Status.LINKED
    assert bad.value == 0, "the link was seen missing or partial"
    ids = [json.loads(line)["id"] for line in
           (legacy / "firing-log.jsonl").read_text().splitlines()]
    expected = {f"old{w}-{i}" for w in range(8) for i in range(per)}
    expected |= {f"new{w}-{i}" for w in range(4) for i in range(per)}
    assert len(ids) == len(expected) == 12 * per
    assert set(ids) == expected
    assert (new / "firing-log.jsonl").read_text() == (legacy / "firing-log.jsonl").read_text()
    assert sorted(p.name for p in (home / ".scar").iterdir()) == ["state"]
