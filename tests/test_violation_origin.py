"""The proposed text can repeat a violation that was already there (#561)."""
import hashlib
import io
import json

import pytest

from scar import cascade, firing_log, hooks, installer, match, symbols
from scar.cli import main
from scar.model import Scar
from scar.store import init_scars


@pytest.mark.parametrize(("written", "prior", "expected"), [
    ("sleep(3)", "", "introduced"),
    ("sleep(3)  # new comment", "sleep(3)  # old comment", "inherited"),
    ("sleep(3)\nsleep(2)", "sleep(3)", "introduced"),
    ("sleep(2)\nsleep(3)", "sleep(3)\nsleep(2)", "inherited"),
    ("sleep(3)\nsleep(3)", "sleep(3)", "inherited"),
    ("SLEEP(3)", "sleep(3)", "introduced"),  # case-insensitive match, exact text
    ("sleep(3)", None, "unknown"),
])
def test_origin_compares_every_distinct_full_match(written, prior, expected):
    # Comparing only the capture group would hide changes outside the digits.
    assert match.classify_origin(r"sleep\(([0-6])\)", written, prior) == expected


def test_origin_bounds_both_texts_before_matching():
    padding = "." * match.MAX_ANCHOR_SCAN
    assert match.classify_origin("[ab]", "a" + padding + "b", "a") == "inherited"
    assert match.classify_origin("a", "a", padding + "a") == "introduced"
    assert match.classify_origin("a", "a", padding[1:] + "a") == "inherited"


def test_origin_accepts_surrogate_text_and_does_not_raise_for_a_bad_pattern():
    assert match.classify_origin(".", "\ud800", "\ud800") == "inherited"
    assert match.classify_origin("[", "a", "a") == "unknown"
    assert match.classify_origin("a", "b", "") == "unknown"


def test_prior_source_covers_every_installed_edit_tool():
    tools = {tool for h in installer.HOOKS + installer.CODEX_HOOKS
             if h["event"] == "PreToolUse" for tool in h["matcher"].split("|")
             if tool != "Bash"}
    tools.update(event for event in installer.CASCADE_EVENTS
                 if event.startswith("pre_") and event != "pre_run_command")
    assert set(match.ORIGIN_SOURCE) == tools
    assert match.ORIGIN_SOURCE == {
        "Edit": "old_string", "MultiEdit": "old_string", "Write": "disk",
        "apply_patch": "disk", "NotebookEdit": "unknown", "pre_write_code": "unknown",
    }


@pytest.fixture
def firing(tmp_path):
    return [(tmp_path / f"{i}.md", Scar(id=i, path_anchors=["src/"], violation=pattern))
            for i, pattern in enumerate(("token", r"limit=\d+", ""), 1)]


@pytest.mark.parametrize(("path", "text", "ids"), [
    ("src/file", "token", {2, 3}),  # another scar's match
    ("src/file", "token", set()),
    ("src/file", "nothing", {1, 2, 3}),
    ("src/file", "x" * match.MAX_ANCHOR_SCAN + "token", {1}),
    ("docs/file", "token", {1}),  # no path anchor
    ("1.md", "token", {1}),  # the scar itself
], ids=["not-shown", "no-ids", "no-hit", "beyond-cap", "not-armed-here", "own-file"])
def test_no_eligible_written_match_means_no_prior_read(
        firing, tmp_path, monkeypatch, path, text, ids):
    def unexpected(*args, **kwargs):
        pytest.fail("looked at the prior before a relevant written match")

    if path == "1.md":
        firing[0][1].path_anchors = [path]
    monkeypatch.setattr(match, "_read_source", unexpected)
    monkeypatch.setattr(match, "classify_origin", unexpected)
    assert match.violation_origins(firing, tmp_path, path, text, tmp_path / path, ids) == {}


def test_one_prior_read_for_all_matched_rules(firing, tmp_path, monkeypatch):
    path = tmp_path / "src/file"
    path.parent.mkdir()
    path.write_text("token limit=4")
    calls = []
    read = match._read_source

    def spy(filename, **kwargs):
        calls.append(filename)
        return read(filename, **kwargs)

    monkeypatch.setattr(match, "_read_source", spy)
    result = match.violation_origins(firing, tmp_path, "src/file", "token limit=3", path, {1, 2})
    assert result == {"1": "inherited", "2": "introduced"}
    assert calls == [str(path)]


def test_no_written_match_bypasses_symbol_source_too(firing, tmp_path, monkeypatch):
    firing[0][1].symbol_anchors = ["calculate"]
    monkeypatch.setattr(symbols, "symbols_available", lambda: True)
    monkeypatch.setattr(match, "_read_source", lambda *a, **kw: pytest.fail("read symbol source"))
    assert match.violation_origins(
        firing, tmp_path, "src/file", "clean", tmp_path / "src/file", {1}) == {}


def test_two_eligible_files_with_the_same_id_cannot_share_a_label(firing, tmp_path):
    firing[1][1].id = 1
    for rules in (firing, firing[::-1]):
        assert match.violation_origins(
            rules, tmp_path, "src/file", "token limit=1", "token limit=4", {1}) == {}


def test_missing_is_empty_but_unreadable_or_nonregular_is_unknown(firing, tmp_path):
    path = tmp_path / "src/file"
    path.parent.mkdir()

    def origin():
        return match.violation_origins(firing, tmp_path, "src/file", "token", path, {1})

    assert origin() == {"1": "introduced"}
    path.write_bytes(b"\xff")
    assert origin() == {"1": "unknown"}
    path.unlink()
    path.mkdir()
    assert origin() == {"1": "unknown"}


def test_prior_sample_is_bounded_without_truncating_symbol_source(tmp_path):
    path = tmp_path / "sample"
    sample = "\u00e9" * match.MAX_ANCHOR_SCAN
    path.write_text(sample + "suffix", encoding="utf-8")
    assert match._read_source(str(path), before_edit=True) == sample
    assert match._read_source(str(path)) == sample + "suffix"


def test_disk_sample_keeps_exact_line_endings_and_ignores_bad_bytes_past_cap(tmp_path):
    path = tmp_path / "sample"
    prefix = "limit=2\r\n"
    sample = prefix + "é" * (match.MAX_ANCHOR_SCAN - len(prefix))
    path.write_bytes(sample.encode("utf-8"))
    assert match._read_source(str(path), before_edit=True) == sample
    path.write_bytes(sample.encode("utf-8") + b"\xff")
    assert match._read_source(str(path), before_edit=True) == sample
    path.write_bytes(sample[:-1].encode("utf-8") + b"\xff")
    assert match._read_source(str(path), before_edit=True) is None


FENCE = r"""---
id: 1
type: fence
title: Keep the retry limit
severity: high
confidence: 0.9
created: 2026-12-19
authors: [mara]
anchors:
  - path: src/
  - pattern: 'limit='
  - command: 'show-limit'
violation: 'limit=[0-6]\b'
evidence:
  - issue: 561
status: active
---

The retry limit is intentional.
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    (root / ".git").mkdir()
    (root / "src").mkdir()
    (init_scars(root) / "0001-retry.fence.md").write_text(FENCE)
    monkeypatch.chdir(root)
    monkeypatch.setenv("SCAR_STATE_DIR", str(root / "state"))
    return root


def _run(monkeypatch, capsys, args, payload, code=0):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(args) == code
    return capsys.readouterr()


def _rows():
    return firing_log.read_firing_log_records(hooks.firing_log_path())


@pytest.mark.parametrize(("tool", "fields", "label"), [
    ("Edit", {"new_string": "limit=2", "old_string": "limit=2 # private-old"}, "inherited"),
    ("Edit", {"new_string": "limit=2", "old_string": ""}, "introduced"),
    ("Edit", {"new_string": "limit=2"}, "unknown"),
    ("Edit", {"new_string": "limit=2", "old_string": []}, "unknown"),
    ("MultiEdit", {"edits": [
        {"old_string": "x", "new_string": "limit=2"},
        {"old_string": "limit=2", "new_string": "x"}]}, "inherited"),
    ("MultiEdit", {"edits": [
        {"old_string": "limit=2", "new_string": "limit=2"},
        {"old_string": "limit=8", "new_string": "limit=3"}]}, "introduced"),
    ("MultiEdit", {"edits": [{"new_string": "limit=2"}]}, "unknown"),
    ("NotebookEdit", {"new_source": "limit=2", "old_string": "limit=2"}, "unknown"),
    ("Write", {"content": "limit=2 # private-new"}, "introduced"),
])
def test_claude_origin_on_a_real_precheck_and_verdict(
        repo, monkeypatch, capsys, tool, fields, label):
    path_key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    payload = {"tool_name": tool, "tool_use_id": "call", "session_id": "s",
               "tool_input": {path_key: str(repo / "src/a.py"), **fields}}
    if tool != "Write":
        def unexpected(*args, **kwargs):
            pytest.fail("payload-based and unknown sources must not read the prior from disk")
        monkeypatch.setattr(match, "_read_source", unexpected)
    assert "Keep the retry limit" in _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    assert _run(monkeypatch, capsys, ["hook", "posttool"], payload).out
    pre, post = _rows()
    assert pre["violation_origin"] == {"1": label}
    assert post["violation_origin_version"] == 1
    assert post["violation_ids"] == [1]
    assert pre["edit_id"] == post["edit_id"] == "call"
    raw = hooks.firing_log_path().read_text()
    for fragment in ("private-old", "private-new", "limit=2", "limit=3", "limit=[0-6]"):
        assert fragment not in raw
        assert hashlib.sha256(fragment.encode()).hexdigest() not in json.dumps(pre)
    assert not hooks.hook_failures_path().exists()


@pytest.mark.parametrize(("tool", "pattern"), [
    ("Edit", r"\s*limit=[0-6]\b"),
    ("MultiEdit", r"\s*limit=[0-6]\b"),
    ("Write", r"limit=[0-6].*"),
    ("Write", r"limit=[0-6]\r?\n"),
])
def test_origin_compares_exact_fields_without_padding(repo, monkeypatch, capsys, tool, pattern):
    (repo / ".scars/0001-retry.fence.md").write_text(FENCE.replace(r"limit=[0-6]\b", pattern))
    target = repo / "src/a.py"
    if tool == "Write":
        text = "limit=2\r\n" if pattern.endswith(r"\n") else "limit=2"
        target.write_bytes(text.encode())
        fields = {"content": text}
    else:
        edit = {"old_string": "limit=2 # before", "new_string": "limit=2 # after"}
        fields = {"edits": [edit]} if tool == "MultiEdit" else edit
    payload = {"tool_name": tool, "tool_input": {"file_path": str(target), **fields}}
    assert _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    assert _rows()[0]["violation_origin"] == {"1": "inherited"}


def test_classification_failure_keeps_the_firing_and_does_not_log_input(repo, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise ValueError("limit=2 private-old private-new")

    monkeypatch.setattr(hooks, "violation_origins", broken)
    payload = {"tool_name": "Edit", "tool_input": {
        "file_path": str(repo / "src/a.py"), "old_string": "limit=3 # private-old",
        "new_string": "limit=2 # private-new"}}
    output = _run(monkeypatch, capsys, ["hook", "precheck"], payload)
    assert "Keep the retry limit" in output.out and not output.err
    (pre,) = _rows()
    assert pre["violation_origin"] == {}
    failure = hooks.hook_failures_path().read_text()
    assert "could not classify an edit" in failure
    persisted = failure + hooks.firing_log_path().read_text()
    for private in ("limit=3", "limit=2", "private-old", "private-new"):
        assert private not in persisted


def test_writer_only_accepts_labels_for_armed_ids(repo, monkeypatch, capsys):
    monkeypatch.setattr(hooks, "violation_origins", lambda *a: {
        "1": "limit=2 # private", "2": "introduced", "private-old": "inherited"})
    payload = {"tool_name": "Write", "tool_input": {
        "file_path": str(repo / "src/a.py"), "content": "limit=2 # private"}}
    assert _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    (pre,) = _rows()
    assert pre["armed_ids"] == [1]
    assert pre["violation_origin"] == {}
    assert "limit=2 # private" not in hooks.firing_log_path().read_text()


def test_hidden_rule_cannot_borrow_the_id_of_a_shown_rule(repo, monkeypatch, capsys):
    hidden = repo / ".scars/0001-retry.fence.md"
    hidden.write_text(FENCE.replace("severity: high", "severity: low"))
    for i in (1, 2, 3):
        shown = FENCE.replace("id: 1", f"id: {i}").replace("retry limit", f"cost {i}")
        shown = shown.replace("violation: 'limit=", "violation: 'cost=")
        (repo / f".scars/{i:04d}-cost.fence.md").write_text(shown)
    reads = []
    monkeypatch.setattr(match, "_read_source", lambda *a, **k: reads.append(a))
    payload = {"tool_name": "Write", "tool_input": {
        "file_path": str(repo / "src/a.py"), "content": "limit=2"}}
    out = _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    assert "Keep the retry limit" not in out
    (pre,) = _rows()
    assert sorted(pre["armed_ids"]) == [1, 2, 3]
    assert pre["violation_origin"] == {}
    assert not reads


@pytest.mark.parametrize(("tool", "fields"), [
    ("Edit", {"old_string": "x", "new_string": "safe", "content": "limit=2"}),
    ("Write", {"content": "safe", "new_string": "limit=2"}),
    ("MultiEdit", {"edits": [{"new_string": "safe"}], "content": "limit=2"}),
    ("MultiEdit", {"edits": [], "content": "limit=2"}),
    ("NotebookEdit", {"new_source": "safe", "content": "limit=2"}),
])
def test_origin_uses_only_the_proposed_field_for_this_tool(
        repo, monkeypatch, capsys, tool, fields):
    payload = {"tool_name": tool, "tool_input": {"file_path": str(repo / "src/a.py"), **fields}}
    assert _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    assert _rows()[0]["violation_origin"] == {}


@pytest.mark.parametrize(("fields", "expected"), [
    ({"content": "limit=2"}, {"1": "unknown"}),
    ({"new_string": "limit=2", "old_string": "limit=2"}, {"1": "unknown"}),
    ({"content": "limit=2", "new_string": "limit=3"}, {}),
])
def test_unnamed_tool_never_guesses_a_prior_or_combines_ambiguous_fields(
        repo, monkeypatch, capsys, fields, expected):
    monkeypatch.setattr(match, "_read_source", lambda *a, **kw: pytest.fail("guessed disk prior"))
    payload = {"tool_input": {"file_path": str(repo / "src/a.py"), **fields}}
    assert _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    assert _rows()[0]["violation_origin"] == expected
    assert not hooks.hook_failures_path().exists()


def test_two_edits_keep_both_verdicts_and_identify_the_new_match(repo, monkeypatch, capsys):
    for filename, before in (("a.py", "limit=2"), ("b.py", "limit=8")):
        payload = {"tool_name": "Edit", "session_id": "s", "tool_use_id": filename,
                   "tool_input": {"file_path": str(repo / "src" / filename),
                                  "old_string": before + " # vendor",
                                  "new_string": "limit=2 # note"}}
        for event in ("precheck", "posttool"):
            assert _run(monkeypatch, capsys, ["hook", event], payload).out
    assert len(_rows()) == 4
    stats = json.loads(_run(monkeypatch, capsys, ["stats", "--json"], {}).out)
    assert stats["compliance"]["V"] == 2
    assert stats["violation_origin"]["per_scar"] == [
        {"repo": str(repo), "id": 1, "introduced": 1, "inherited": 1, "unknown": 0, "unjoined": 0}]


@pytest.mark.parametrize("unreadable", [False, True])
def test_write_uses_disk_before_the_edit_and_never_assumes_a_read_failure_is_new(
        repo, monkeypatch, capsys, unreadable):
    target = repo / "src/a.py"
    target.write_text("limit=3")
    if unreadable:
        monkeypatch.setattr(match, "_read_source", lambda *a, **kw: None)
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(target), "content": "limit=3"}}
    assert _run(monkeypatch, capsys, ["hook", "precheck"], payload).out
    assert _rows()[0]["violation_origin"] == {"1": "unknown" if unreadable else "inherited"}
    assert not hooks.hook_failures_path().exists()


def test_no_match_zero_hit_and_command_have_empty_maps(repo, monkeypatch, capsys):
    monkeypatch.setenv("SCAR_LOG_ZERO_HITS", "1")

    def unexpected(*args, **kwargs):
        pytest.fail("no origin read without a match")

    monkeypatch.setattr(match, "_read_source", unexpected)
    for rel in ("src/a.py", "docs/a.py"):
        payload = {"tool_name": "Write", "tool_input": {"file_path": str(repo / rel),
                                                         "content": "limit=8" if rel.startswith("src") else "x"}}
        _run(monkeypatch, capsys, ["hook", "precheck"], payload)
        _run(monkeypatch, capsys, ["hook", "posttool"], payload)
    _run(monkeypatch, capsys, ["hook", "precheck-command"],
         {"tool_name": "Bash", "tool_input": {"command": "show-limit"}})
    edit, verdict, zero, command = _rows()
    assert edit["violation_origin"] == zero["violation_origin"] == command["violation_origin"] == {}
    assert verdict["violation_ids"] == [] and verdict["violation_origin_version"] == 1
    assert not hooks.hook_failures_path().exists()


def test_windsurf_block_has_unknown_origin_and_the_retry_is_unjoined(repo, monkeypatch, capsys):
    payload = {"agent_action_name": "pre_write_code", "trajectory_id": "t",
               "tool_info": {"file_path": str(repo / "src/a.py"),
                             "edits": [{"old_string": "limit=2", "new_string": "limit=2"}]}}
    _run(monkeypatch, capsys, ["cascade-hook"], payload, code=cascade.BLOCK_EXIT)
    _run(monkeypatch, capsys, ["cascade-hook"], payload)
    payload["agent_action_name"] = "post_write_code"
    _run(monkeypatch, capsys, ["cascade-hook"], payload)
    pre, post = _rows()
    assert pre["violation_origin"] == {"1": "unknown"}
    assert "edit_id" not in pre and "edit_id" not in post
    assert post["violation_origin_version"] == 1
    stats = json.loads(_run(monkeypatch, capsys, ["stats", "--json"], {}).out)
    (counts,) = stats["violation_origin"]["per_scar"]
    assert counts["unjoined"] == 1 and counts["unknown"] == 0
