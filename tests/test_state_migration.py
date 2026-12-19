"""Raw session ids written before #547 are removed by the file's own owner.

The stop drafter owns `drafter-log.jsonl` and the `drafted-*` markers, so on a
Stop it drops the old raw `session` field from log rows and deletes markers
named after a raw id. Nothing about this needs `scar gc` or a user.
"""

from __future__ import annotations

import io
import json
import subprocess

import pytest

from scar import hooks
from scar.cli import main

RAW = "SENTINEL-old-raw-id-91c2"
KEY = "ab" * 32   # a well-formed 64-hex key


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / ".scars").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    return r


def stop(monkeypatch, repo, tmp_path, *, abandonment=True, session_id="s-now"):
    t = tmp_path / "t.jsonl"
    text = "abandoning this approach entirely" if abandonment else "all good"
    t.write_text(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": text}]}}))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"session_id": session_id, "transcript_path": str(t), "cwd": str(repo)})))
    return main(["hook", "stop-drafter"])


def old_row(session, **extra):
    return {"ts": "2026-12-01T10:00:00", "repo": "/r", "session": session,
            "signals": {"revert_language": 1}, **extra}


def log_lines(tmp_path):
    return (tmp_path / "state" / "drafter-log.jsonl").read_text().splitlines()


def test_old_rows_lose_the_session_field_and_keep_everything_else(
        repo, tmp_path, monkeypatch, capsys):
    new = {"ts": "2026-12-05T10:00:00", "repo": "/r", "session_key": KEY,
           "absent_keys": [], "signals": {"x": 1}}
    (tmp_path / "state" / "drafter-log.jsonl").write_text(
        json.dumps(old_row(RAW, extra_field="kept")) + "\n"
        + "not json at all\n"
        + json.dumps(new) + "\n"
        + json.dumps(old_row("unknown")) + "\n")
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    lines = log_lines(tmp_path)
    assert json.loads(lines[0]) == {"ts": "2026-12-01T10:00:00", "repo": "/r",
                                    "signals": {"revert_language": 1},
                                    "extra_field": "kept"}
    assert lines[1] == "not json at all"
    assert json.loads(lines[2]) == new
    assert "session" not in json.loads(lines[3])
    assert RAW not in "\n".join(lines)


def test_markers_named_after_a_raw_id_are_deleted_and_good_ones_kept(
        repo, tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    # legacy: everything <= 0.41 wrote, which has no format version
    legacy = (f"drafted-{RAW}", "drafted-unknown", f"drafted-{KEY}",
              f"drafted-{hooks.NO_SESSION_BUCKET}")
    # current and future formats carry a version, and are not this sweep's
    versioned = (f"drafted-s1-{KEY}", f"drafted-s1-{hooks.NO_SESSION_BUCKET}",
                 "drafted-s2-whatever-a-newer-scar-writes")
    for name in legacy + versioned:
        (state / name).touch()
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    left = sorted(p.name for p in state.glob("drafted-*"))
    assert left == sorted([*versioned, hooks.DRAFTER_MIGRATED])


def test_it_runs_even_when_the_stop_has_nothing_to_draft(
        repo, tmp_path, monkeypatch, capsys):
    (tmp_path / "state" / f"drafted-{RAW}").touch()
    assert stop(monkeypatch, repo, tmp_path, abandonment=False) == 0
    assert not list((tmp_path / "state").glob(f"drafted-{RAW}"))
    assert capsys.readouterr().out == ""


def test_the_migrated_signal_stops_every_later_stop_from_reading_the_log(
        repo, tmp_path, monkeypatch, capsys):
    (tmp_path / "state" / "drafter-log.jsonl").write_text(json.dumps(old_row(RAW)) + "\n")
    calls = []
    real = hooks._drop_raw_session
    monkeypatch.setattr(hooks, "_drop_raw_session", lambda t: calls.append(1) or real(t))
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    assert calls == [1]
    assert (tmp_path / "state" / hooks.DRAFTER_MIGRATED).exists()


def test_a_row_appended_between_read_and_replace_is_not_lost(
        repo, tmp_path, monkeypatch, capsys):
    """Two Stops at once: the other one appends after this one read the log. The
    migration notices the size moved, replaces nothing and does not mark itself
    done, so the next Stop redoes it on the log as it now is."""
    log = tmp_path / "state" / "drafter-log.jsonl"
    log.write_text(json.dumps(old_row(RAW)) + "\n")
    appended = json.dumps({"ts": "t", "repo": "/r", "session_key": KEY,
                           "absent_keys": [], "signals": {}}) + "\n"
    real = hooks._drop_raw_session

    def racing(text):
        out = real(text)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(appended)
        return out
    monkeypatch.setattr(hooks, "_drop_raw_session", racing)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    assert appended in log.read_text(), "the concurrent row was lost"
    assert not (tmp_path / "state" / hooks.DRAFTER_MIGRATED).exists()
    monkeypatch.setattr(hooks, "_drop_raw_session", real)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    text = log.read_text()
    assert appended in text and RAW not in text
    assert (tmp_path / "state" / hooks.DRAFTER_MIGRATED).exists()


def test_a_migration_failure_is_recorded_and_changes_nothing_else(
        repo, tmp_path, monkeypatch, capsys):
    def boom(_text):
        raise RuntimeError("disk on fire")
    (tmp_path / "state" / "drafter-log.jsonl").write_text(json.dumps(old_row(RAW)) + "\n")
    monkeypatch.setattr(hooks, "_drop_raw_session", boom)
    assert stop(monkeypatch, repo, tmp_path) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "block"          # the Stop itself is unchanged
    failures = [json.loads(x) for x in
                hooks.hook_failures_path().read_text().splitlines()]
    assert [f["hook"] for f in failures] == ["drafter-migration"]
    # reported once, not on every Stop: the done marker is written regardless
    assert (tmp_path / "state" / hooks.DRAFTER_MIGRATED).exists()
    assert RAW not in json.dumps(failures)


# --- Windsurf's block-once memory (cascade-fire-state.json) -----------------

def _fire_file(tmp_path):
    return tmp_path / "state" / "cascade-fire-state.json"


def test_fire_state_drops_keys_that_are_not_filed_under_a_session_bucket(
        repo, tmp_path):
    import time

    from scar import cascade
    now = time.time()
    _fire_file(tmp_path).write_text(json.dumps({
        f"{RAW}|1|/t": now, "unknown|1|/t": now, "garbage": now,
        f"{KEY}|1|/t": now,                       # legacy: no format version
        f"s1:{KEY}|1|/t": now, f"s1:{hooks.NO_SESSION_BUCKET}|2|/t": now,
        "s2:a-newer-scar|3|/t": now}))
    kept = cascade._load_fire_state()
    assert set(kept) == {f"s1:{KEY}|1|/t", f"s1:{hooks.NO_SESSION_BUCKET}|2|/t",
                         "s2:a-newer-scar|3|/t"}
    # the file itself is cleaned on the same call, not at the next block
    assert set(json.loads(_fire_file(tmp_path).read_text())) == set(kept)
    assert RAW not in _fire_file(tmp_path).read_text()


def test_fire_state_that_needs_no_cleaning_is_not_rewritten(repo, tmp_path, monkeypatch):
    import time

    from scar import cascade
    _fire_file(tmp_path).write_text(json.dumps({f"s1:{KEY}|1|/t": time.time()}))
    writes = []
    monkeypatch.setattr(cascade, "atomic_write_text", lambda *a, **k: writes.append(a))
    cascade._load_fire_state()
    assert writes == []


def test_a_failed_cleanup_of_fire_state_still_returns_the_good_keys(
        repo, tmp_path, monkeypatch):
    import time

    from scar import cascade
    _fire_file(tmp_path).write_text(json.dumps(
        {f"{RAW}|1|/t": time.time(), f"s1:{KEY}|1|/t": time.time()}))

    def boom(*a, **k):
        raise OSError("read-only")
    monkeypatch.setattr(cascade, "atomic_write_text", boom)
    assert set(cascade._load_fire_state()) == {f"s1:{KEY}|1|/t"}


# --- the format version: a sweep removes only what <= 0.41 wrote -------------

def test_the_done_marker_is_versioned_so_no_sweep_matches_it_and_gc_still_expires_it(
        repo, tmp_path, monkeypatch):
    import os
    import time

    from scar import gc
    assert hooks.DRAFTER_MIGRATED.startswith(f"drafted-{hooks.SESSION_FORMAT}-")
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    done = tmp_path / "state" / hooks.DRAFTER_MIGRATED
    assert done.exists()
    old = time.time() - 10 * 86400
    os.utime(done, (old, old))
    assert gc.prune_markers(tmp_path / "state", 7) == [done]


def test_a_marker_the_drafter_writes_now_survives_its_own_sweep(
        repo, tmp_path, monkeypatch):
    stop(monkeypatch, repo, tmp_path, session_id="live")
    key = hooks.hash_session_key("claude-code", "live")
    assert (tmp_path / "state" / f"drafted-{hooks.SESSION_FORMAT}-{key}").exists()
    # a later Stop of the same session finds its marker and does not redraft
    (tmp_path / "state" / hooks.DRAFTER_MIGRATED).unlink()   # force a sweep
    stop(monkeypatch, repo, tmp_path, session_id="live")
    assert (tmp_path / "state" / f"drafted-{hooks.SESSION_FORMAT}-{key}").exists()


# --- errors never carry data -------------------------------------------------

def failure_rows(tmp_path):
    p = hooks.hook_failures_path()
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def assert_sentinel_in_no_file_body(tmp_path):
    leaks = [str(p) for p in (tmp_path / "state").rglob("*")
             if p.is_file() and RAW.encode() in p.read_bytes()]
    assert not leaks, leaks


def test_a_marker_that_cannot_be_deleted_is_recorded_without_its_name(
        repo, tmp_path, monkeypatch):
    """A directory named like a marker: unlink fails with the full path in the
    exception text, and that path carries the raw id."""
    (tmp_path / "state" / f"drafted-{RAW}").mkdir()
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    rows = failure_rows(tmp_path)
    assert [r["hook"] for r in rows] == ["drafter-migration"]
    assert RAW not in json.dumps(rows)
    assert_sentinel_in_no_file_body(tmp_path)


def test_a_log_that_cannot_be_rewritten_is_recorded_without_its_path(
        repo, tmp_path, monkeypatch):
    log = tmp_path / "state" / "drafter-log.jsonl"
    log.write_text(json.dumps(old_row(RAW)) + "\n")

    def boom(path, *a, **k):
        raise OSError(f"cannot replace {path} for {RAW}")
    monkeypatch.setattr(hooks, "atomic_write_text", boom)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    rows = failure_rows(tmp_path)
    assert [r["hook"] for r in rows] == ["drafter-migration"]
    assert RAW not in json.dumps(rows)


def test_a_fire_state_that_cannot_be_rewritten_is_recorded_without_its_path(
        repo, tmp_path, monkeypatch):
    import time

    from scar import cascade
    _fire_file(tmp_path).write_text(json.dumps({f"{RAW}|1|/t": time.time()}))

    def boom(path, *a, **k):
        raise OSError(f"cannot replace {path} for {RAW}")
    monkeypatch.setattr(cascade, "atomic_write_text", boom)
    cascade._load_fire_state()
    rows = failure_rows(tmp_path)
    assert [r["hook"] for r in rows] == ["fire-state-migration"]
    assert RAW not in json.dumps(rows)


def test_other_callers_still_record_the_exception_text(repo, tmp_path):
    hooks.record_hook_failure("somewhere", RuntimeError("the useful text"))
    assert failure_rows(tmp_path)[-1]["message"] == "the useful text"


# --- best effort, once -------------------------------------------------------

def test_one_undeletable_marker_is_reported_once_and_the_rest_are_still_removed(
        repo, tmp_path, monkeypatch):
    state = tmp_path / "state"
    (state / "drafted-aaa-undeletable").mkdir()          # sorts first
    (state / "drafted-zzz-legacy").touch()
    (state / "drafted-unknown").touch()
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    assert len(failure_rows(tmp_path)) == 1                # no retry storm
    assert (state / hooks.DRAFTER_MIGRATED).exists()
    assert not (state / "drafted-zzz-legacy").exists()
    assert not (state / "drafted-unknown").exists()


# --- the log is rewritten byte for byte except the rows that change ----------

def test_rows_without_the_old_field_stay_byte_for_byte(repo, tmp_path, monkeypatch):
    log = tmp_path / "state" / "drafter-log.jsonl"
    odd = ('{"ts": "t", "note": "line\u2028sep and \u0085 nel", "signals": {}}\n'
           .encode("utf-8"))
    bad = b'\xff\xfe not utf-8 at all\n'
    crlf = b'{"ts": "t"}\r\n'
    log.write_bytes(odd + bad + json.dumps(old_row(RAW)).encode() + b"\n" + crlf
                    + b'{"ts": "last, no newline"}')
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    out = log.read_bytes()
    assert out.startswith(odd + bad)
    assert out.endswith(crlf + b'{"ts": "last, no newline"}')
    assert RAW.encode() not in out


def test_the_log_keeps_its_file_mode(repo, tmp_path, monkeypatch):
    import os
    log = tmp_path / "state" / "drafter-log.jsonl"
    log.write_text(json.dumps(old_row(RAW)) + "\n")
    os.chmod(log, 0o640)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    assert (log.stat().st_mode & 0o777) == 0o640
    assert RAW not in log.read_text()


def test_a_symlinked_log_stays_a_symlink_and_its_target_is_rewritten(
        repo, tmp_path, monkeypatch):
    target = tmp_path / "elsewhere.jsonl"
    target.write_text(json.dumps(old_row(RAW)) + "\n")
    link = tmp_path / "state" / "drafter-log.jsonl"
    link.symlink_to(target)
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    assert link.is_symlink()
    assert RAW not in target.read_text()
