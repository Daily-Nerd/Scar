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
    (h / ".claude").mkdir()  # an installed Claude Code: the link scheme applies
    return h


def _new(h):
    return h / ".scar" / "state"


def _legacy(h):
    return h / ".claude" / "scar-state"


def test_resolve_makes_a_link_to_the_legacy_folder(home):
    res = state.resolve()
    assert res.status is state.Status.LINKED
    assert res.path == _new(home)
    assert os.readlink(_new(home)) == str(_legacy(home))


def test_state_dir_writes_land_in_the_legacy_folder(home):
    d = state.state_dir()
    d.mkdir(parents=True, exist_ok=True)  # what every writer does first
    (d / "firing-log.jsonl").write_text("{}\n")
    assert (_legacy(home) / "firing-log.jsonl").read_text() == "{}\n"


def test_the_link_is_made_in_one_atomic_symlink_call(home, monkeypatch):
    """symlink() onto the final name is atomic: ~/.scar/state is never missing
    then partial, and it refuses to overwrite anything already there."""
    real = os.symlink
    calls = []

    def symlink(src, dst, *a, **k):
        calls.append((Path(src), Path(dst)))
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "symlink", symlink)
    assert state.resolve().status is state.Status.LINKED
    assert calls == [(_legacy(home), _new(home))]
    assert sorted(p.name for p in (home / ".scar").iterdir()) == ["state"]


def test_a_foreign_link_planted_just_before_creation_is_never_overwritten(home, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real = os.symlink

    def plant_then_symlink(src, dst, *a, **k):
        real(elsewhere, dst)  # lands between the lstat and our symlink
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "symlink", plant_then_symlink)
    res = state.resolve()
    assert res.status is state.Status.FOREIGN_LINK
    assert res.path == _legacy(home)
    assert os.readlink(_new(home)) == str(elsewhere)


def test_our_own_link_planted_just_before_creation_counts_as_linked(home, monkeypatch):
    real = os.symlink

    def racer_first(src, dst, *a, **k):
        real(src, dst)  # another process won with the same link
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "symlink", racer_first)
    assert state.resolve().status is state.Status.LINKED


def test_a_real_folder_planted_just_before_creation_is_left_alone(home, monkeypatch):
    real = os.symlink

    def plant_dir(src, dst, *a, **k):
        os.mkdir(dst)
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "symlink", plant_dir)
    assert state.resolve().status is state.Status.OCCUPIED
    assert os.path.isdir(_new(home)) and not os.path.islink(_new(home))


def test_writes_survive_the_legacy_folder_being_deleted_by_hand(home):
    """state_dir() hands writers the real folder, so their mkdir(parents)
    recreates it; the link, a name only, points at it again."""
    import shutil

    d = state.state_dir()
    d.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(_legacy(home))
    assert not _new(home).exists()  # dangling
    d = state.state_dir()
    d.mkdir(parents=True, exist_ok=True)  # what every writer does first
    (d / "firing-log.jsonl").write_text("row\n")
    assert (_new(home) / "firing-log.jsonl").read_text() == "row\n"
    assert state.resolve().status is state.Status.LINKED


def test_state_dir_is_the_real_folder_while_resolve_names_the_link(home):
    assert state.resolve().path == _new(home)
    assert state.state_dir() == _legacy(home)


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
    for _ in range(1000):
        assert state.state_dir() == _legacy(home)
    assert calls == {"lstat": 2000, "readlink": 2000}


def test_override_makes_no_filesystem_call_and_creates_no_link(home, tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "x"))

    def forbidden(*a, **k):
        raise AssertionError("override touched the filesystem")

    for name in ("lstat", "stat", "mkdir", "symlink", "replace", "readlink"):
        monkeypatch.setattr(os, name, forbidden)
    assert state.resolve().status is state.Status.OVERRIDE
    monkeypatch.undo()
    assert [p.name for p in home.iterdir()] == [".claude"]
    assert list((home / ".claude").iterdir()) == []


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
    assert not _legacy(home).exists()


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
    assert not (home / ".scar").exists()  # a failed attempt leaves no empty folder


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
    d = state.state_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "firing-log.jsonl").write_text("row\n")
    assert list(elsewhere.iterdir()) == []
    assert os.readlink(_new(home)) == str(elsewhere)
    assert (_legacy(home) / "firing-log.jsonl").read_text() == "row\n"


def test_fallback_when_the_legacy_path_is_a_file(home):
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


# --- review fixes (#538): resolving never creates a host's folder -------------
# `home` (above) has ~/.claude, the link scheme; `fresh` has no ~/.claude.


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    h = tmp_path / "freshhome"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    return h


def _scar_cli(fresh, tmp_path, *argv, cwd=None):
    """Run the real CLI in a child with HOME = a temp dir and nothing ambient."""
    import subprocess
    import sys

    nobin = tmp_path / "nobin"
    nobin.mkdir(exist_ok=True)
    env = {"HOME": str(fresh), "PATH": str(nobin), "LANG": "C.UTF-8",
           "CODEX_HOME": str(fresh / ".codex")}
    return subprocess.run(
        [sys.executable, "-c", "import sys; from scar.cli import main; sys.exit(main(sys.argv[1:]))", *argv],
        env=env, cwd=cwd or tmp_path, capture_output=True, text=True, timeout=120)


def test_resolve_never_creates_a_host_folder(home):
    """A link to a legacy folder that does not exist yet is fine: writers
    mkdir the real path when they write."""
    res = state.resolve()
    assert res.status is state.Status.LINKED
    assert not _legacy(home).exists()
    assert os.readlink(_new(home)) == str(_legacy(home))


def test_a_dangling_link_still_resolves_and_a_writer_makes_the_folder(home):
    state.resolve()
    d = state.state_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "firing-log.jsonl").write_text("row\n")
    assert (_new(home) / "firing-log.jsonl").read_text() == "row\n"


def test_fresh_machine_gets_a_real_state_folder_and_no_claude_folder(fresh):
    res = state.resolve()
    assert res.status is state.Status.OWN_HOME
    assert res.path == _new(fresh) and state.state_dir() == _new(fresh)
    assert _new(fresh).is_dir() and not _new(fresh).is_symlink()
    assert not (fresh / ".claude").exists()


def test_the_real_home_is_kept_on_later_runs(fresh):
    state.resolve()
    (state.state_dir() / "firing-log.jsonl").write_text("a\n")
    for _ in range(3):
        assert state.resolve().status is state.Status.OWN_HOME
    assert (_new(fresh) / "firing-log.jsonl").read_text() == "a\n"
    assert not (fresh / ".claude").exists()


def test_a_claude_folder_appearing_later_does_not_move_a_scar_made_home(fresh):
    state.resolve()
    (_legacy(fresh)).mkdir(parents=True)
    res = state.resolve()
    assert res.status is state.Status.OWN_HOME and res.path == _new(fresh)
    assert not _new(fresh).is_symlink()


def test_doctor_reports_rows_an_older_cli_wrote_elsewhere(fresh):
    state.resolve()
    _legacy(fresh).mkdir(parents=True)
    (_legacy(fresh) / "firing-log.jsonl").write_text("old\n")
    text = "\n".join(state.describe())
    assert str(_legacy(fresh)) in text and "older" in text
    assert (_legacy(fresh) / "firing-log.jsonl").read_text() == "old\n"  # never merged or moved


def test_a_real_state_folder_without_the_marker_is_not_ours(fresh):
    _new(fresh).mkdir(parents=True)
    assert state.resolve().status is state.Status.OCCUPIED


def test_the_real_home_is_made_atomically_with_its_marker(fresh):
    state.resolve()
    assert sorted(p.name for p in (fresh / ".scar").iterdir()) == ["state"]
    assert (_new(fresh) / state.HOME_MARKER).exists()


def test_legacy_blocked_is_read_not_created(home):
    _legacy(home).write_text("file")
    res = state.resolve()
    assert res.status is state.Status.LEGACY_BLOCKED
    assert _legacy(home).read_text() == "file"
    assert not os.path.lexists(_new(home))


def test_doctor_flags_a_linked_target_that_is_a_file(home):
    state.resolve()
    _legacy(home).write_text("file")
    text = "\n".join(state.describe())
    assert "unusable" in text


def test_doctor_accepts_a_linked_target_that_is_absent(home):
    state.resolve()
    assert "unusable" not in "\n".join(state.describe())


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs permission bits")
def test_doctor_flags_an_unwritable_linked_target(home):
    state.resolve()
    _legacy(home).mkdir()
    _legacy(home).chmod(0o500)
    try:
        assert "unusable" in "\n".join(state.describe())
    finally:
        _legacy(home).chmod(0o700)


@pytest.mark.parametrize("argv", [("hook", "status"), ("check", "nothing.py")])
def test_a_human_command_on_a_fresh_home_never_creates_claude(fresh, tmp_path, argv):
    proc = _scar_cli(fresh, tmp_path, *argv)
    assert not (fresh / ".claude").exists(), proc.stderr
    assert _new(fresh).is_dir() and not _new(fresh).is_symlink()


def test_a_hook_write_on_a_fresh_home_never_creates_claude(fresh):
    from scar import hooks

    hooks.record_hook_failure("pre-tool", RuntimeError("boom"))
    assert not (fresh / ".claude").exists()
    assert (_new(fresh) / "hook-failures.jsonl").exists()


def test_fresh_home_does_not_detect_claude(fresh, tmp_path):
    from scar import hosts

    state.resolve()
    found = hosts.detect_hosts(fresh, None, path_env=str(tmp_path))
    assert [h.name for h in found if h.present] == []


def test_codex_only_home_installs_codex_as_the_only_host(fresh, tmp_path):
    (fresh / ".codex").mkdir()
    proc = _scar_cli(fresh, tmp_path, "hook", "install")
    assert "only unserved host detected" in proc.stdout, proc.stdout + proc.stderr
    assert "codex" in proc.stdout
    assert not (fresh / ".claude").exists()


def test_skill_install_detection_is_unaffected_by_state(fresh, tmp_path):
    from scar import hosts

    state.resolve()
    (fresh / ".codex").mkdir()
    found = hosts.detect_hosts(fresh, None, kind="skill", path_env=str(tmp_path))
    assert [h.name for h in found if h.present] == ["codex"]


def _fresh_resolver(go, out):
    go.wait()
    out.put(state.resolve().status.value)


@pytest.mark.skipif(os.name == "nt", reason="needs fork")
@pytest.mark.parametrize("round_", range(10))
def test_racing_first_runs_on_a_fresh_home_all_agree(fresh, round_):
    ctx = mp.get_context("fork")
    go, out = ctx.Event(), ctx.Queue()
    procs = [ctx.Process(target=_fresh_resolver, args=(go, out)) for _ in range(8)]
    for p in procs:
        p.start()
    go.set()
    for p in procs:
        p.join(30)
    assert [p.exitcode for p in procs] == [0] * 8
    assert {out.get(timeout=5) for _ in procs} == {"own-home"}
    assert sorted(p.name for p in (fresh / ".scar").iterdir()) == ["state"]
    assert not (fresh / ".claude").exists()


def test_a_notice_for_a_blocked_legacy_path_is_still_shown(home):
    _legacy(home).write_text("file")
    assert state.notice() is not None
    assert state.notice() is not None  # cannot be recorded, so said again
