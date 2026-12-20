"""What a Bash call checked after a firing (#550)."""
import hashlib
import io
import json
from pathlib import Path

import pytest

from scar import clock, config, firing_log, hooks
from scar.cli import main
from scar.near_miss import classify_command
from scar.store import init_scars


@pytest.mark.parametrize(("command", "kind"), [
    ("rg -n needle .scars/", "search"),
    ("rg --files .scars", "search"),
    ("grep -r -e needle -- .scars/a.md", "search"),
    ("git grep needle -- .scars/a.md", "search"),
    ("find .scars -name '*.md'", "search"),
    ("fd -e md needle .scars", "search"),
    ("cat './.scars/a b.md'", "read"),
    ("head -n 10 .scars/a.md", "read"),
    ("tail -20 .scars/a.md", "read"),
    ("sed -n '1,4p' .scars/a.md", "read"),
    ("less .scars/a.md", "read"),
    ("scar check --overlap .scars/", "scar"),
    ("scar inject --path=.scars/a.md", "scar"),
    ("scar inject --path .scars/a.md", "scar"),
    ("scar lint .scars", "scar"),
])
def test_area_check_requires_a_path_operand(command, kind):
    check = classify_command(command, [".scars/"])
    assert (check.command_class, check.grade, check.path_overlap_count) == (kind, "area_check", 1)


@pytest.mark.parametrize("command", [
    "rg .scars", "rg .scars unrelated", "git grep .scars -- docs",
    "rg -g .scars needle docs", "grep -e .scars docs", "rg --glob=.scars needle",
    "fd .scars docs", "find docs -name .scars", "sed -n .scars docs",
    "sed -i 's/a/b/' .scars/a.md", "scar inject --content .scars --path docs",
    "scar lint", "scar why .scars", "git add .scars", "cat unrelated > .scars/a.md",
    "cat unrelated && echo .scars", "cat unrelated\nprintf .scars", "cat unrelated # .scars",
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
    check = classify_command("cat a.py ../src/b.py /repo/src/c.py /other/src/d.py",
                             ["src/"], root=root, cwd=root / "src")
    assert check.path_overlap_count == 3
    assert classify_command("cat src/a.py", ["src/"], root=root, cwd=root / "docs").grade is None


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
    assert not _bash(repo, monkeypatch, capsys)
    assert sorted((r["scar_id"], r["seconds_since_firing"]) for r in _rows()) == [(1, 0), (2, 1800)]
    assert not hooks.hook_failures_path().exists()


@pytest.mark.parametrize("tool_use_id", ["checking", None])
def test_command_cannot_answer_its_own_firing(repo, monkeypatch, capsys, tool_use_id):
    output = _bash(repo, monkeypatch, capsys, "rg also-fires payments/", tool_use_id=tool_use_id)
    assert "Keep the interval" in output
    assert not _rows()
    assert not hooks.hook_failures_path().exists()


def test_matched_exit_writes_only_after_firing_and_reuses_the_scan(repo, monkeypatch, capsys):
    _fire(repo)
    events = []
    append = firing_log.append_record
    scan = hooks.ScarStore.scan

    def scanned(store):
        events.append("scan")
        return scan(store)

    def wrote(path, record):
        events.append(path.name)
        append(path, record)

    monkeypatch.setattr(hooks.ScarStore, "scan", scanned)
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
