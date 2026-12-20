"""The near-miss file (#550): its one path owner, its one writer, its reader.

`near-miss.jsonl` holds rows about what an agent ran shortly after a scar
fired on an edit or command. It is a separate file from the firing log so no firing-log
reader (stats, cooldown, reviews) can ever see it, and a row has a CLOSED set
of fields so no command text, and no hash of one, can be put in it.
"""
import json

import pytest

from scar import firing_log, hooks, state
from scar.cli import main
from scar.firing_log import (NEAR_MISS_KIND, append_near_miss, near_miss_path,
                             read_firing_log_records, read_near_misses)

ROW = {"ts": "2026-12-19T10:00:00", "repo": "/r", "session_key": "a" * 64, "scar_id": 19,
       "grade": "area_check", "seconds_since_firing": 60, "command_class": "search",
       "path_overlap_count": 1}


@pytest.fixture
def sdir(tmp_path, monkeypatch):
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "X"))
    return tmp_path / "X"


def _rows(sdir):
    return [json.loads(x) for x in (sdir / "near-miss.jsonl").read_text().splitlines()]


def test_the_path_is_the_state_dir_plus_the_file_name(sdir):
    assert near_miss_path() == sdir / "near-miss.jsonl"


def test_the_path_follows_a_state_dir_that_moves(tmp_path, monkeypatch):
    for name in ("A", "B"):
        monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / name))
        assert near_miss_path() == tmp_path / name / "near-miss.jsonl"


def test_append_stamps_kind_and_lands_in_the_state_dir_only(sdir):
    assert append_near_miss(dict(ROW)) is True
    (rec,) = _rows(sdir)
    assert rec["kind"] == NEAR_MISS_KIND == "near_miss"
    assert rec["scar_id"] == 19 and rec["grade"] == "area_check"
    assert not (sdir / "firing-log.jsonl").exists()
    assert not (sdir / "candidate-activity.jsonl").exists()


def test_append_has_no_path_parameter():
    import inspect
    assert list(inspect.signature(append_near_miss).parameters) == ["record"]


def test_no_state_writes_and_creates_nothing(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCAR_STATE_DIR", raising=False)
    monkeypatch.setattr(firing_log, "state_dir", lambda: state.NO_STATE)
    assert near_miss_path() == state.NO_STATE / "near-miss.jsonl"
    assert append_near_miss(dict(ROW)) is False
    assert list(home.iterdir()) == []


def test_an_io_failure_raises_and_records_nothing_itself(tmp_path, monkeypatch):
    """The caller in hooks owns fail-open and record_hook_failure."""
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("SCAR_STATE_DIR", str(blocker / "sub"))
    with pytest.raises(OSError):
        append_near_miss(dict(ROW))
    assert not hooks.hook_failures_path().exists()


# ---- the row is a closed set of fields ----------------------------------------

def test_firing_arm_is_absent_and_declared_absent_before_slice_2(sdir):
    append_near_miss(dict(ROW))
    (rec,) = _rows(sdir)
    assert "firing_arm" not in rec               # never "treated", never "none", never null
    assert rec["absent_keys"] == ["firing_arm"]


def test_a_present_firing_arm_is_not_declared_absent(sdir):
    append_near_miss({**ROW, "firing_arm": "held_out"})
    (rec,) = _rows(sdir)
    assert rec["firing_arm"] == "held_out" and rec["absent_keys"] == []


@pytest.mark.parametrize("key", list(ROW))
def test_each_observation_requires_all_its_fields(sdir, key):
    with pytest.raises(ValueError):
        append_near_miss({k: v for k, v in ROW.items() if k != key})
    assert not near_miss_path().exists()


@pytest.mark.parametrize("bad", [
    {"ts": "2026-12-19"}, {"repo": ""}, {"repo": "rg payments"},
    {"session_key": None}, {"session_key": "raw-session-id"},
    {"scar_id": True}, {"scar_id": 0}, {"seconds_since_firing": -1},
    {"path_overlap_count": "rg payments"}, {"path_overlap_count": False},
    {"firing_arm": "rg payments"}, {"absent_keys": ["rg payments"]},
    {"grade": ["echo"]}, {"command_class": {}}, {"kind": "candidate"},
])
def test_metadata_cannot_be_used_to_append_free_text(sdir, bad):
    with pytest.raises(ValueError):
        append_near_miss({**ROW, **bad})
    assert not near_miss_path().exists()


@pytest.mark.parametrize("extra", [
    {"command": "rg SENTINEL-command-text src/payments"},
    {"command_hash": "ab" * 32},
    {"argv": ["rg", "x"]},
    {"path": "src/payments/x.py"},
], ids=lambda e: next(iter(e)))
def test_a_field_outside_the_closed_set_is_refused_and_nothing_is_written(sdir, extra):
    with pytest.raises(ValueError, match="not a near-miss field"):
        append_near_miss({**ROW, **extra})
    assert not sdir.exists() or not (sdir / "near-miss.jsonl").exists()


@pytest.mark.parametrize("bad", [
    {"grade": "treated"}, {"grade": None}, {"command_class": "bash"},
    {"command_class": "SEARCH"},
], ids=repr)
def test_an_unknown_grade_or_command_class_is_refused(sdir, bad):
    with pytest.raises(ValueError):
        append_near_miss({**ROW, **bad})
    assert not (sdir / "near-miss.jsonl").exists()


@pytest.mark.parametrize("cls", ["search", "read", "scar", "other", "unparsed"])
@pytest.mark.parametrize("grade", ["area_check", "echo"])
def test_every_listed_grade_and_class_is_accepted(sdir, grade, cls):
    assert append_near_miss({**ROW, "grade": grade, "command_class": cls}) is True


def test_a_row_from_the_writer_has_exactly_the_documented_fields(sdir):
    append_near_miss(dict(ROW))
    (rec,) = _rows(sdir)
    assert set(rec) == {"kind", "ts", "repo", "session_key", "scar_id", "grade",
                        "seconds_since_firing", "command_class", "path_overlap_count",
                        "absent_keys"}


# ---- the reader --------------------------------------------------------------

def test_the_reader_returns_only_near_miss_rows_and_survives_a_bad_line(sdir):
    sdir.mkdir()
    path = sdir / "near-miss.jsonl"
    path.write_bytes(
        json.dumps({**ROW, "kind": "near_miss", "scar_id": 1}).encode() + b"\n"
        + b'{"scar_id": 2, "s": "\xff"}\n' + b"garbage\n" + b"[1]\n"
        + json.dumps({"kind": "candidate", "scar_id": 3}).encode() + b"\n"
        + json.dumps({"scar_id": 4}).encode() + b"\n"       # no kind: never a near miss
        + json.dumps({**ROW, "kind": "near_miss", "scar_id": 5}).encode() + b"\n")
    assert [r["scar_id"] for r in read_near_misses(path)] == [1, 5]


def test_the_reader_reads_a_missing_file_or_directory_as_no_rows(tmp_path):
    assert read_near_misses(tmp_path / "absent.jsonl") == []
    (tmp_path / "d").mkdir()
    assert read_near_misses(tmp_path / "d") == []


def test_no_firing_log_reader_yields_a_near_miss_row(tmp_path):
    """Even pointed at the wrong file, the firing-log reader drops them."""
    path = tmp_path / "log.jsonl"
    path.write_text(json.dumps({"n": 1}) + "\n"
                    + json.dumps({**ROW, "kind": "near_miss"}) + "\n"
                    + json.dumps({"n": 2}) + "\n")
    assert read_firing_log_records(path) == [{"n": 1}, {"n": 2}]
    assert read_firing_log_records(path, tail=2) == [{"n": 2}]


# ---- near-miss rows change no existing report --------------------------------

def _fire(repo, ts, target, scar_ids, armed, edit_id):
    return {"ts": ts, "repo": str(repo), "target": target, "scar_ids": scar_ids,
            "count": len(scar_ids), "armed_ids": armed, "edit_id": edit_id,
            "anchor_kind": "edit", "verdict_expected": bool(armed)}


def test_stats_cooldown_and_reviews_are_unchanged_by_a_near_miss_file(
        tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo-a"
    repo.mkdir()
    (repo / ".scars").mkdir()
    monkeypatch.chdir(repo)
    sdir = tmp_path / "state"
    sdir.mkdir()
    monkeypatch.setenv("SCAR_STATE_DIR", str(sdir))
    log = sdir / "firing-log.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in [
        _fire(repo.resolve(), "2026-08-30T09:00:00", "a.py", [1], [1], "e1"),
        _fire(repo.resolve(), "2026-08-30T09:01:00", "b.py", [1, 2], [1, 2], "e2"),
        _fire(repo.resolve(), "2026-08-30T09:02:00", "c.py", [], [], "e3")]))

    def snapshot():
        capsys.readouterr()
        rc = main(["stats", "--json"])
        stats = json.loads(capsys.readouterr().out)
        return (rc, stats, hooks._recently_fired(str(repo.resolve()), "a.py"),
                read_firing_log_records(log), log.read_bytes())

    before = snapshot()
    assert before[0] == 0 and before[1]["injection_rate"] == 0.667
    for _ in range(3):
        append_near_miss({**ROW, "repo": str(repo.resolve())})
    assert (sdir / "near-miss.jsonl").exists()
    assert snapshot() == before
