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
    for name in (f"drafted-{RAW}", "drafted-unknown", f"drafted-{KEY}",
                 f"drafted-{hooks.NO_SESSION_BUCKET}"):
        (state / name).touch()
    stop(monkeypatch, repo, tmp_path, abandonment=False)
    left = sorted(p.name for p in state.glob("drafted-*"))
    assert left == sorted([f"drafted-{KEY}", f"drafted-{hooks.NO_SESSION_BUCKET}",
                           hooks.DRAFTER_MIGRATED])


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
    assert not (tmp_path / "state" / hooks.DRAFTER_MIGRATED).exists()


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
        f"{KEY}|1|/t": now, f"{hooks.NO_SESSION_BUCKET}|2|/t": now}))
    kept = cascade._load_fire_state()
    assert set(kept) == {f"{KEY}|1|/t", f"{hooks.NO_SESSION_BUCKET}|2|/t"}
    # the file itself is cleaned on the same call, not at the next block
    assert set(json.loads(_fire_file(tmp_path).read_text())) == set(kept)
    assert RAW not in _fire_file(tmp_path).read_text()


def test_fire_state_that_needs_no_cleaning_is_not_rewritten(repo, tmp_path, monkeypatch):
    import time

    from scar import cascade
    _fire_file(tmp_path).write_text(json.dumps({f"{KEY}|1|/t": time.time()}))
    writes = []
    monkeypatch.setattr(cascade, "atomic_write_text", lambda *a, **k: writes.append(a))
    cascade._load_fire_state()
    assert writes == []


def test_a_failed_cleanup_of_fire_state_still_returns_the_good_keys(
        repo, tmp_path, monkeypatch):
    import time

    from scar import cascade
    _fire_file(tmp_path).write_text(json.dumps(
        {f"{RAW}|1|/t": time.time(), f"{KEY}|1|/t": time.time()}))

    def boom(*a, **k):
        raise OSError("read-only")
    monkeypatch.setattr(cascade, "atomic_write_text", boom)
    assert set(cascade._load_fire_state()) == {f"{KEY}|1|/t"}
