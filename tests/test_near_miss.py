"""What a Bash call checked after a firing (#550)."""
import hashlib
import io
import json
import time
from pathlib import Path

import pytest

from scar import clock, config, firing_log, hooks, near_miss
from scar.cli import main
from scar.match import MAX_ANCHOR_SCAN
from scar.near_miss import classify_command
from scar.store import init_scars
from test_holdout import entry
from test_holdout_config import experiment


@pytest.mark.parametrize(("command", "kind"), [
    ("rg -n needle .scars/", "search"),
    ("rg --files .scars", "search"),
    ("rg -efoo .scars", "search"),
    ("rg -i -e 'a b' .scars", "search"),
    ("rg 'a|b' .scars | head", "search"),
    ("grep -r -e needle -- .scars/a.md", "search"),
    ("git grep needle -- .scars/a.md", "search"),
    ("git grep -r needle .scars/a.md", "search"),
    ("git grep --no-index -n -- needle .scars/", "search"),
    ("git grep -e needle HEAD -- .scars/", "search"),
    ("rg --encoding utf-8 --max-filesize 1M needle .scars/", "search"),
    ("find .scars -name '*.md'", "search"),
    ("fd -e md needle .scars", "search"),
    ("cat './.scars/a b.md'", "read"),
    ("cat -e .scars/x", "read"),
    ("cat -T .scars/x", "read"),
    ("head -n 10 .scars/a.md", "read"),
    ("tail -20 .scars/a.md", "read"),
    ("tail -f .scars/file.log", "read"),
    ("sed -n '1,4p' .scars/a.md", "read"),
    ("less .scars/a.md", "read"),
    ("scar check --overlap .scars/", "scar"),
    ("scar inject --path=.scars/a.md", "scar"),
    ("scar inject --path .scars/a.md", "scar"),
    ("scar --root . lint", "scar"),
    ("bash -lc 'rg needle .scars/'", "search"),
])
def test_area_check_requires_a_path_operand(command, kind):
    check = classify_command(command, [".scars/"])
    assert (check.command_class, check.grade, check.path_overlap_count) == (kind, "area_check", 1)


@pytest.mark.parametrize("command", [
    "rg .scars", "rg .scars unrelated", "git grep .scars -- docs",
    "rg -g .scars needle docs", "grep -e .scars docs", "rg --glob=.scars needle",
    "rg --sort path .scars docs", "rg --sortr modified .scars docs",
    "git grep --no-index -n -- .scars/ docs/", "git grep -r .scars/ docs/",
    "rg --encoding utf-8 .scars/ docs/", "rg --max-filesize 1M .scars/ docs/",
    "rg -r .scars needle docs", "rg --type-add .scars needle docs",
    "fd .scars docs", "find docs -name .scars", "sed -n .scars docs",
    "git grep needle .scars -- docs", "sed -n -i '1p' .scars/file",
    "sed -i 's/a/b/' .scars/a.md", "scar inject --content .scars --path docs",
    "scar lint .scars", "scar inject .scars", "scar --root . check docs",
    "scar lint", "scar why .scars", "git add .scars", "cat unrelated > .scars/a.md",
    "cat unrelated && echo .scars", "cat unrelated\nprintf .scars", "cat unrelated # .scars",
    "cat unrelated # note\necho .scars",
    "echo 'rg needle .scars'", "ls .scars", "bat .scars", "cat ''", "cat ../.scars",
])
def test_neither_a_search_term_nor_arbitrary_text_is_a_checked_path(command):
    check = classify_command(command, [".scars/"])
    assert check.grade is None and check.path_overlap_count == 0


def test_overlap_counts_paths_not_matching_anchors_and_accepts_directory_queries():
    check = classify_command("cat src src/a.py docs | head", ["src/a.py", "src/b.py"])
    assert check.grade == "area_check" and check.path_overlap_count == 2
    assert classify_command("cat src", ["srcx/file"]).grade is None


def test_paths_are_relative_to_the_command_cwd_and_must_be_inside_the_repo():
    root = Path("/repo")
    parsed = near_miss.parse_command("cat a.py ../src/b.py /repo/src/c.py /other/src/d.py",
                                     root=root, cwd=root / "src")
    assert classify_command(parsed, ["src/"]).path_overlap_count == 3
    parsed = near_miss.parse_command("cat src/a.py", root=root, cwd=root / "docs")
    assert classify_command(parsed, ["src/"]).grade is None


def test_an_echo_is_a_literal_source_even_in_another_command_and_beats_area_check():
    sources = (r"token\s*=", "bad-flag", "")
    check = classify_command("printf bad-flag", [], *sources)
    assert (check.command_class, check.grade, check.path_overlap_count) == ("other", "echo", 0)
    both = classify_command(r"rg 'token\s*=' src", ["src/"], *sources)
    assert (both.command_class, both.grade, both.path_overlap_count) == ("search", "echo", 1)
    assert classify_command("printf 'token ='", [], *sources).grade is None


@pytest.mark.parametrize("command", ["rg 'missing-quote .scars", "cat .scars \\", "", "   "])
def test_unparsed_text_never_gets_a_grade(command):
    check = classify_command(command, [".scars/"], ".scars")
    assert (check.command_class, check.grade, check.path_overlap_count) == ("unparsed", None, 0)


def test_large_input_is_never_partially_classified_or_sent_to_shlex(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unbounded tokenization on the hook path")

    monkeypatch.setattr(near_miss.shlex, "shlex", unexpected)
    script = "rg needle payments/ " + "x" * MAX_ANCHOR_SCAN
    for command in (script, ["bash", "-lc", script], ["rg", script, "payments/"]):
        result = classify_command(command, ["payments/"], "needle")
        assert (result.command_class, result.grade) == ("unparsed", None)


# A search that also fires this scar must still look for an EARLIER reminder.
SCAR = r"""---
id: 1
type: fence
title: Preserve the retry interval
severity: high
confidence: 0.9
created: 2026-12-19
authors: [mara]
anchors:
  - path: payments/
  - pattern: 'retry\s*='
  - command: 'also-fires'
evidence:
  - issue: 550
violation: 'too-fast'
status: active
---

Keep the interval.
"""
NOW = "2026-12-19T10:01:00"
SESSION = "session-raw-sentinel"
KEY = hooks.hash_session_key(hooks.CLAUDE_CODE_RUNTIME, SESSION)
NEEDLE = "private-search-sentinel"
SEARCH = f"rg {NEEDLE} payments/"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / ".git").mkdir()
    scars = init_scars(root)
    (scars / "0001-retry.fence.md").write_text(SCAR)
    (scars / "config.json").write_text('{"near_miss": {"scars": [1]}}')
    (root / "payments").mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setenv("SCAR_STATE_DIR", str(root / "state"))
    monkeypatch.setattr(clock, "now", lambda: NOW)
    return root


def _fire(repo, /, **changes):
    firing_log.append_record(hooks.firing_log_path(), {
        "ts": "2026-12-19T10:00:00", "repo": str(repo), "session_key": KEY,
        "target": "payments/a.py", "anchor_kind": "edit", "scar_ids": [1],
        "armed_ids": [], "demoted_ids": [1], "edit_id": "previous", **changes,
    })


def _bash(repo, monkeypatch, capsys, command=SEARCH, **changes):
    payload = {"cwd": str(repo), "session_id": SESSION, "tool_use_id": "checking",
               "tool_input": {"command": command}, "tool_name": "Bash", **changes}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "precheck-command"]) == 0
    result = capsys.readouterr()
    assert not result.err
    return result.out


def _rows():
    return firing_log.read_near_misses(firing_log.near_miss_path())


def _no_leak(repo):
    files = [p for p in (repo / "state").rglob("*") if p.is_file()]
    assert files
    for secret in (NEEDLE, SEARCH, SESSION, hashlib.sha256(SEARCH.encode()).hexdigest()):
        assert all(secret.encode() not in p.read_bytes() and secret not in p.name for p in files)


def test_recent_shown_scar_counts_without_an_armed_tripwire(repo, monkeypatch, capsys):
    _fire(repo)
    before = hooks.firing_log_path().read_bytes()
    assert _bash(repo, monkeypatch, capsys) == ""
    assert _rows() == [{
        "kind": "near_miss", "ts": NOW, "repo": str(repo), "session_key": KEY,
        "scar_id": 1, "grade": "area_check", "seconds_since_firing": 60,
        "command_class": "search", "path_overlap_count": 1, "absent_keys": ["firing_arm"],
    }]
    assert hooks.firing_log_path().read_bytes() == before
    _no_leak(repo)


@pytest.mark.parametrize(("session", "arm"), [("example-2", "held_out"), ("example-7", "treated")])
@pytest.mark.parametrize("runtime", ["claude-code", "codex"])
def test_nonmatching_bash_checks_follow_both_arms_without_explicit_near_miss_config(
        repo, monkeypatch, capsys, session, arm, runtime):
    (repo / ".scars/config.json").write_text(json.dumps({
        "experiments": {"holdout": [experiment(scars=[1])]},
    }))
    # Pick the same arm independently in each host's session namespace.
    if runtime == "codex":
        from scar.disposition import assign_arm
        session = next(raw for raw in (f"example-{i}" for i in range(100))
                       if assign_arm("retry-v1", hooks.hash_session_key(runtime, raw), 1, 0.25) == arm)
    hook = "precheck-command" if runtime == "claude-code" else "codex-pretool"
    loads = []
    load = config.load
    monkeypatch.setattr(config, "load", lambda p: loads.append(p) or load(p))
    for index, command in enumerate(("also-fires", SEARCH)):
        monkeypatch.setattr(clock, "now", lambda: NOW if index else "2026-12-19T10:00:00")
        payload = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command},
                   "session_id": session, "tool_use_id": f"command-{index}"}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert main(["hook", hook]) == 0
        text = capsys.readouterr().out
        assert bool(text) == (index == 0 and arm == "treated")
        if index == 0:
            assert not _rows()
    assert len(loads) == 2  # one per command, shared by assignment and capture
    (row,) = _rows()
    assert (row["seconds_since_firing"], row["firing_arm"], row["absent_keys"]) == (60, arm, [])
    assert row["grade"] == "area_check"
    assert all(value not in json.dumps(row) for value in (session, "also-fires", SEARCH, NEEDLE))
    assert not hooks.hook_failures_path().exists()


@pytest.mark.parametrize(("metadata", "ids", "arm"), [
    ({"1": entry()}, [], "held_out"), ({"1": entry(arm="treated")}, [1], "treated"),
    ({}, [1], "none"), ({"1": entry(arm=[])}, [1], None),
])
def test_age_and_group_come_from_the_same_latest_distinct_event(
        repo, monkeypatch, capsys, metadata, ids, arm):
    _fire(repo, edit_id="earlier", ts="2026-12-19T09:47:00", holdout={"1": entry(arm="treated")})
    _fire(repo, edit_id="latest", scar_ids=ids, holdout=metadata)
    _fire(repo, edit_id="latest", ts=NOW, scar_ids=ids, holdout=metadata, demoted_ids=[])
    assert not _bash(repo, monkeypatch, capsys)
    (row,) = _rows()
    assert row["seconds_since_firing"] == 60
    assert row.get("firing_arm") == arm
    assert row["absent_keys"] == (["firing_arm"] if arm is None else [])
    _no_leak(repo)


@pytest.mark.parametrize("tool_use_id", ["checking", None])
def test_held_command_cannot_answer_its_own_firing(repo, monkeypatch, capsys, tool_use_id):
    (repo / ".scars/config.json").write_text(json.dumps({
        "experiments": {"holdout": [experiment(scars=[1])]},
    }))
    assert not _bash(repo, monkeypatch, capsys, "rg also-fires payments/",
                     tool_use_id=tool_use_id, session_id="example-2")
    assert not _rows()
    assert not hooks.hook_failures_path().exists()


def test_invalid_held_entry_cannot_create_an_observation(repo, monkeypatch, capsys):
    _fire(repo, scar_ids=[], holdout={"1": entry(prereg_sha256=None)})
    assert not _bash(repo, monkeypatch, capsys)
    assert not _rows()


@pytest.mark.parametrize("new_first", [True, False])
@pytest.mark.parametrize("other", [{}, {"holdout": {}}, {"holdout": {"1": entry(arm="treated")}}])
def test_a_second_delivery_that_showed_the_rule_disqualifies_the_held_group(
        repo, monkeypatch, capsys, new_first, other):
    hidden = {"scar_ids": [], "holdout": {"1": entry()}}
    first, second = (hidden, other) if new_first else (other, hidden)
    _fire(repo, **first)
    _fire(repo, ts=NOW, **second)
    assert not _bash(repo, monkeypatch, capsys)
    (row,) = _rows()
    assert "firing_arm" not in row and row["absent_keys"] == ["firing_arm"]
    assert row["seconds_since_firing"] == 60


@pytest.mark.parametrize(("command", "subdir", "counts"), [
    ("scar --root .. check payments/ --json", "docs", True),
    ("scar --root=.. inject --path payments/", "docs", True),
    ("scar --root .. lint", "docs", True),
    ("scar --root .. check docs/", "payments", False),
    ("scar --root /unrelated check payments/", "", False),
    ("scar --root=/unrelated inject --path payments/", "", False),
    ("scar --root '' check payments/", "", False),
])
def test_pinned_root_selects_the_store_and_the_path_base(
        repo, monkeypatch, capsys, command, subdir, counts):
    _fire(repo)
    (repo / "docs").mkdir()
    assert not _bash(repo, monkeypatch, capsys, command, cwd=str(repo / subdir))
    assert [r["path_overlap_count"] for r in _rows()] == ([1] if counts else [])
    assert not hooks.hook_failures_path().exists()


def test_no_config_requires_no_stat_or_open_after_store_scan(repo, monkeypatch, capsys):
    path = repo / ".scars" / "config.json"
    path.unlink()
    real_stat, real_open = Path.stat, Path.open

    def guarded(fn):
        def check(p, *args, **kw):
            assert p != path, "extra config I/O"
            return fn(p, *args, **kw)
        return check

    monkeypatch.setattr(Path, "stat", guarded(real_stat))
    monkeypatch.setattr(Path, "open", guarded(real_open))
    assert not _bash(repo, monkeypatch, capsys)
    assert not hooks.hook_failures_path().exists()
    assert not firing_log.near_miss_path().exists()


@pytest.mark.parametrize("source", [r"retry\s*=", "too-fast"])
def test_echo_after_a_command_firing(repo, monkeypatch, capsys, source):
    _fire(repo, anchor_kind="command", target="also-fires")
    assert not _bash(repo, monkeypatch, capsys, f"printf '{source}'")
    (row,) = _rows()
    assert (row["grade"], row["command_class"], row["path_overlap_count"]) == ("echo", "other", 0)
    assert source not in json.dumps(row)


@pytest.mark.parametrize("changes", [
    None, {"repo": "/other"}, {"session_key": "a" * 64}, {"session_key": None},
    {"ts": "2026-12-19T09:30:59"}, {"ts": "2026-12-19T10:01:01"},
    {"ts": None}, {"ts": "not a time"}, {"ts": "2026-12-19T10:00:00+00:00"},
    {"scar_ids": [2], "armed_ids": [1]}, {"scar_ids": [True, 1.0, "1", {}]},
    {"scar_ids": 1}, {"edit_id": "checking"}, {"verdict_observed": True},
    {"anchor_kind": {}}, {"anchor_kind": None}, {"anchor_kind": "unknown"},
    {"kind": "candidate"}, {"kind": "near_miss"},
])
def test_no_eligible_prior_firing_writes_nothing(repo, monkeypatch, capsys, changes):
    if changes is not None:
        _fire(repo, **changes)
    assert not _bash(repo, monkeypatch, capsys)
    assert not firing_log.near_miss_path().exists()
    assert not hooks.hook_failures_path().exists()


def test_latest_distinct_firing_per_scar_and_inclusive_window(repo, monkeypatch, capsys):
    scars = repo / ".scars"
    (scars / "0002-second.fence.md").write_text(SCAR.replace("id: 1", "id: 2"))
    (scars / "config.json").write_text('{"near_miss": {"scars": [1, 2, 1]}}')
    _fire(repo, ts="2026-12-19T09:31:00", scar_ids=[1, 2])
    _fire(repo, ts="2026-12-19T09:31:01", scar_ids=[1, 2])  # same call via another channel
    _fire(repo, ts=NOW, edit_id="other-call")
    _fire(repo, ts="2026-12-19T09:45:00", edit_id=None)
    _fire(repo, ts=[], edit_id=None)
    _fire(repo, scar_ids=[{}], edit_id=None)
    calls = []
    tokenize = near_miss.shlex.shlex

    def spy(*args, **kw):
        calls.append(1)
        return tokenize(*args, **kw)

    monkeypatch.setattr(near_miss.shlex, "shlex", spy)
    assert not _bash(repo, monkeypatch, capsys)
    assert sorted((r["scar_id"], r["seconds_since_firing"]) for r in _rows()) == [(1, 0), (2, 1800)]
    assert len(calls) == 1
    assert not hooks.hook_failures_path().exists()


@pytest.mark.parametrize("tool_use_id", ["checking", None])
def test_command_cannot_answer_its_own_firing(repo, monkeypatch, capsys, tool_use_id):
    output = _bash(repo, monkeypatch, capsys, "rg also-fires payments/", tool_use_id=tool_use_id)
    assert "Keep the interval" in output
    assert not _rows()
    assert not hooks.hook_failures_path().exists()


@pytest.mark.parametrize("write_fails", [True, False])
def test_no_call_id_does_not_mean_discard_the_last_line(
        repo, monkeypatch, capsys, write_fails):
    _fire(repo, edit_id=None)
    append = hooks.append_record

    def write(path, record):
        if write_fails:
            raise OSError("firing log write failed")
        append(path, record)
        # Another session appended between this firing and the history read.
        _fire(repo, session_key="0" * 64, ts=NOW)

    monkeypatch.setattr(hooks, "append_record", write)
    assert "Keep the interval" in _bash(
        repo, monkeypatch, capsys, "rg also-fires payments/", tool_use_id=None)
    (row,) = _rows()
    assert row["seconds_since_firing"] == 60
    assert hooks.hook_failures_path().exists() is write_fails
    if write_fails:
        assert json.loads(hooks.hook_failures_path().read_text())["hook"] == "firing-log"


def test_duplicate_call_with_changed_demotion_does_not_restart_window(repo, monkeypatch, capsys):
    # The cooldown uses epoch seconds. Keep that clock on the same day too.
    epoch = time.mktime(time.strptime(NOW, "%Y-%m-%dT%H:%M:%S"))
    monkeypatch.setattr(time, "time", lambda: epoch)
    for ts in ("2026-12-19T09:30:59", "2026-12-19T09:31:00"):
        monkeypatch.setattr(clock, "now", lambda: ts)
        assert _bash(repo, monkeypatch, capsys, "also-fires", tool_use_id="same-call")
    rows = firing_log.read_firing_log_records(hooks.firing_log_path())
    assert [r["demoted_ids"] for r in rows] == [[], [1]]
    monkeypatch.setattr(clock, "now", lambda: NOW)
    assert not _bash(repo, monkeypatch, capsys)
    assert not _rows()
    assert not hooks.hook_failures_path().exists()


def test_matched_exit_writes_only_after_firing_and_reuses_the_scan(repo, monkeypatch, capsys):
    _fire(repo)
    events = []
    append = firing_log.append_record
    scan = hooks.ScarStore._inventory

    def scanned(store):
        events.append("scan")
        return scan(store)

    def wrote(path, record):
        events.append(path.name)
        append(path, record)

    monkeypatch.setattr(hooks.ScarStore, "_inventory", scanned)
    monkeypatch.setattr(hooks, "append_record", wrote)
    monkeypatch.setattr(firing_log, "append_record", wrote)
    assert "Keep the interval" in _bash(repo, monkeypatch, capsys, "rg also-fires payments/")
    assert events == ["scan", "firing-log.jsonl", "near-miss.jsonl"]
    (row,) = _rows()
    assert row["seconds_since_firing"] == 60


@pytest.mark.parametrize("session", [None, "", 42])
def test_missing_session_does_not_even_read_config_or_stat_a_transcript(
        repo, monkeypatch, capsys, session):
    def unexpected(*a, **kw):
        pytest.fail("capture tried I/O before it had a session key")

    monkeypatch.setattr(hooks, "_context_bytes", unexpected)
    monkeypatch.setattr(config, "load", unexpected)
    monkeypatch.setattr(hooks, "read_firing_log_records", unexpected)
    assert not _bash(repo, monkeypatch, capsys, session_id=session, transcript_path="/t")
    assert not firing_log.near_miss_path().exists()


@pytest.mark.parametrize("raw", [None, "{}", "not JSON", '{"signed_from": "x"}',
                                 '{"near_miss": {"scars": []}}', '{"near_miss": {"scars": "1"}}'])
def test_capture_off_never_opens_the_firing_log(repo, monkeypatch, capsys, raw):
    path = repo / ".scars" / "config.json"
    if raw is None:
        path.unlink()
    else:
        path.write_text(raw)

    def unexpected(*a, **kw):
        pytest.fail("read the log when capture was off")

    monkeypatch.setattr(firing_log, "read_state_lines", unexpected)
    assert not _bash(repo, monkeypatch, capsys)
    assert not firing_log.near_miss_path().exists()
    assert not hooks.hook_failures_path().exists()


def test_only_the_last_500_lines_are_read(repo, monkeypatch, capsys):
    _fire(repo)
    with hooks.firing_log_path().open("a") as stream:
        stream.write("null\n" * 500)
    calls = []
    read = firing_log.read_state_lines

    def spy(path, *, tail=None):
        calls.append((path, tail))
        return read(path, tail=tail)

    monkeypatch.setattr(firing_log, "read_state_lines", spy)
    assert not _bash(repo, monkeypatch, capsys)
    assert calls == [(hooks.firing_log_path(), 500)]
    assert not firing_log.near_miss_path().exists()


def test_writer_failure_is_reported_without_command_text(repo, monkeypatch, capsys):
    _fire(repo)

    def fail(_row):
        raise ValueError(f"private data: {SEARCH}")

    monkeypatch.setattr(firing_log, "append_near_miss", fail)
    assert not _bash(repo, monkeypatch, capsys)
    assert not _rows()
    failure = json.loads(hooks.hook_failures_path().read_text())
    assert failure["hook"] == "near-miss" and failure["exc_type"] == "ValueError"
    _no_leak(repo)


def test_unreadable_history_is_reported_but_missing_history_is_quiet(repo, monkeypatch, capsys):
    assert not _bash(repo, monkeypatch, capsys)
    assert not hooks.hook_failures_path().exists()
    hooks.firing_log_path().mkdir(parents=True)
    assert not _bash(repo, monkeypatch, capsys)
    assert not _rows()
    failure = json.loads(hooks.hook_failures_path().read_text())
    assert failure["hook"] == "near-miss" and failure["exc_type"] == "IsADirectoryError"
    _no_leak(repo)
