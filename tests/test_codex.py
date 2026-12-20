"""Native Codex hook payloads and plugin-facing hook commands (#243)."""

import hashlib
import io
import json

import pytest

from scar import clock, codex, firing_log
from scar.cli import main
from scar.codex import PatchTarget, parse_apply_patch
from scar.store import init_scars

FENCE = r"""---
id: 1
type: fence
title: Sleep is 7s for vendor window
severity: critical
confidence: 0.9
created: 2026-08-28
authors: [mara]
anchors:
  - path: payments/
  - pattern: 'lower.{0,20}sleep'
evidence:
  - issue: 243
violation: 'sleep\([0-6]\)'
status: active
---

Do not lower the sleep.
"""

COMMAND_SCAR = r"""---
id: 2
type: deadend
title: Bare uv sync strips extras
severity: high
confidence: 0.9
created: 2026-08-28
authors: [mara]
anchors:
  - command: 'uv sync(?!.* --all-extras)'
evidence:
  - issue: 243
status: active
---

Always run uv sync --all-extras.
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-sleep.fence.md").write_text(FENCE)
    (tmp_path / ".scars" / "0002-uv.deadend.md").write_text(COMMAND_SCAR)
    (tmp_path / "payments").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def feed(monkeypatch, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


def out_json(capsys):
    output = capsys.readouterr().out.strip()
    return json.loads(output) if output else None


def codex_patch(repo, patch, response=None, tool_use_id="exec-test-1"):
    payload = {
        "session_id": "session-test",
        "turn_id": "turn-test",
        "cwd": str(repo),
        "hook_event_name": "PreToolUse",
        "tool_name": "apply_patch",
        "tool_use_id": tool_use_id,
        "tool_input": {"command": patch},
    }
    if response is not None:
        payload["hook_event_name"] = "PostToolUse"
        payload["tool_response"] = response
    return payload


def test_parse_apply_patch_covers_add_update_move_delete_and_multiple_files():
    patch = """*** Begin Patch
*** Add File: payments/new.py
+time.sleep(7)
*** Update File: payments/old.py
*** Move to: payments/moved.py
@@
-time.sleep(7)
+time.sleep(3)
*** Delete File: payments/gone.py
*** End Patch"""
    assert parse_apply_patch(patch) == [
        PatchTarget("payments/new.py", "time.sleep(7)", written="time.sleep(7)", new_file=True),
        PatchTarget("payments/old.py", "time.sleep(3)", written=None),
        PatchTarget("payments/moved.py", "time.sleep(3)", written="time.sleep(3)"),
        PatchTarget("payments/gone.py", "", written=None),
    ]


@pytest.mark.parametrize("patch", [
    "not a patch",
    "*** Begin Patch\n*** Unknown File: x.py\n+x = 1\n*** End Patch",
    "*** Begin Patch\n*** Add File: \n+x = 1\n*** End Patch",
    "*** Begin Patch\n*** Move to: x.py\n*** End Patch",
])
def test_parse_apply_patch_rejects_malformed_programs(patch):
    assert parse_apply_patch(patch) == []


@pytest.mark.parametrize("patch", [
    "not a patch",
    "*** Begin Patch\n*** Update File: x.py\n@@\n+time.sleep(3)\n*** End Patch",
], ids=["malformed", "no-store"])
def test_codex_no_target_never_records_a_failure_or_firing(tmp_path, monkeypatch, capsys, patch):
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    for hook, response in (("codex-pretool", None), ("codex-posttool", SUCCESS)):
        feed(monkeypatch, codex_patch(tmp_path, patch, response))
        assert main(["hook", hook]) == 0
        assert capsys.readouterr() == ("", "")
    assert not (state / "firing-log.jsonl").exists()
    assert not (state / "hook-failures.jsonl").exists()


def test_codex_pretool_injects_once_across_multiple_files(
        repo, monkeypatch, capsys):
    patch = """*** Begin Patch
*** Update File: payments/a.py
@@
+lower the sleep to 3
*** Update File: payments/b.py
@@
+lower the sleep to 4
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert ctx.count("Sleep is 7s for vendor window") == 1
    assert "Do not lower the sleep." in ctx

    records = [json.loads(line) for line in
               (repo / "state" / "firing-log.jsonl").read_text().splitlines()]
    assert records == [{
        "ts": records[0]["ts"],
        "repo": str(repo),
        "target": str(repo / "payments" / "a.py"),
        "scar_ids": [1],
        "count": 1,
        # #266: which fired scars carried a violation: tripwire and could
        # therefore be recorded as violated. Always present, even when empty —
        # `[]` is "none armed", a MISSING key is "row predates the field".
        "armed_ids": [1],
        "holdout": {},
        "violation_origin": {},
        # #277: this row's writer can also RESOLVE the expectation. armed_ids
        # alone says a verdict is owed; this says one is actually coming, so a
        # row that predates the mechanism is unplaceable rather than unresolved.
        "verdict_expected": True,
        "demoted_ids": [],
        # #284: WHY each demoted id was demoted, keyed by str(id). `{}` is
        # "nothing demoted"; a MISSING key is "row predates the field" and
        # reads as unknown reason, never as path-only.
        "demotion_reasons": {},
        "runtime": "codex",
        # #278: Codex emits advisory context only, so this firing could not
        # have refused the apply_patch. Written, never inferred from the
        # runtime string at read time.
        "block_capable": False,
        "edit_id": "exec-test-1",
        # #547: the host's session_id, hashed. The raw id is never written.
        "session_key": hashlib.sha256(
            b"scar-session-v1\0codex\0session-test").hexdigest(),
        # #310: this payload has no transcript_path, and the row says so
        # rather than leaving the missing context_bytes ambiguous.
        "absent_keys": ["context_bytes"],
        # #286: what matched before top_k, split by signal. `count` is the
        # injected list; this is the census. Omitted only by a writer that
        # did not count, which no shipped writer is.
        "matched": {"total": 1, "content": 1, "path_only": 0},
        # #294: an apply_patch row is an EDIT row. Without the kind on the
        # row the aggregator cannot tell it from a shell-command firing and
        # counts both against the observed-edit denominator.
        "anchor_kind": "edit",
        # Which anchor kinds matched each fired scar, keyed by str(id).
        "matched_by": {"1": ["path", "content_pattern"]},
    }]


def test_codex_pretool_records_path_only_demotion_reason(repo, monkeypatch, capsys):
    """#284 on the Codex path. A patch touching an anchored file with content
    that matches nothing demotes to a one-liner for being path-only, and the
    row must carry that reason, not just the id."""
    patch = """*** Begin Patch
*** Update File: payments/a.py
@@
+x = 1
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    rec = json.loads((repo / "state" / "firing-log.jsonl").read_text().strip().splitlines()[-1])
    assert rec["demoted_ids"] == [1]
    assert rec["demotion_reasons"] == {"1": "path-only"}


def test_codex_pretool_census_is_per_row(repo, monkeypatch, capsys):
    """#286: Codex writes one row per file, so each row carries ITS file's
    census. payments/a.py hits the sleep scar on content; brand/b.py hits a
    brand-only path scar and nothing on content. Two rows, two censuses."""
    (repo / ".scars" / "0003-brand.fence.md").write_text(
        FENCE.replace("id: 1", "id: 3").replace("payments/", "brand/")
             .replace("  - pattern: 'lower.{0,20}sleep'\n", ""))
    patch = """*** Begin Patch
*** Update File: payments/a.py
@@
+lower the sleep to 3
*** Update File: brand/b.py
@@
+x = 1
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    rows = {r["target"]: r for r in
            (json.loads(line) for line in (repo / "state" / "firing-log.jsonl").read_text().splitlines())}
    assert rows[str(repo / "payments" / "a.py")]["matched"] == {"total": 1, "content": 1, "path_only": 0}
    assert rows[str(repo / "brand" / "b.py")]["matched"] == {"total": 1, "content": 0, "path_only": 1}


def test_codex_zero_hit_row_carries_an_all_zero_census(repo, monkeypatch, capsys):
    """#286: a zero-hit row (opt-in, #217) was observed and matched nothing.
    That is a fact, so it carries {0,0,0} rather than omitting the key: the
    omission convention is for a writer that did not count, and this one
    did. Keyed by the same relative path _targets already guarantees is
    inside the store."""
    monkeypatch.setenv("SCAR_LOG_ZERO_HITS", "1")
    patch = """*** Begin Patch
*** Update File: docs/readme.md
@@
+hello
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    rec = json.loads((repo / "state" / "firing-log.jsonl").read_text().strip())
    assert rec["scar_ids"] == []
    assert rec["violation_origin"] == {}
    assert rec["matched"] == {"total": 0, "content": 0, "path_only": 0}


def test_codex_pretool_accepts_absolute_path_inside_repo(repo, monkeypatch, capsys):
    patch = f"""*** Begin Patch
*** Update File: {repo / 'payments' / 'retry.py'}
@@
+lower the sleep to 3
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert "Do not lower the sleep." in str(out_json(capsys))


def test_codex_pretool_ignores_path_outside_repo(repo, monkeypatch, capsys, tmp_path):
    outside = tmp_path.parent / "outside.py"
    patch = f"""*** Begin Patch
*** Add File: {outside}
+lower the sleep to 3
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys) is None
    assert not (repo / "state" / "firing-log.jsonl").exists()


@pytest.mark.parametrize("command", [
    "rg retry payments/", ["bash", "-lc", "rg retry payments/"],
    ["/bin/zsh", "-c", "rg retry payments/"], ["rg", "retry", "payments/"],
])
def test_codex_bash_checks_a_prior_patch_in_its_own_session(repo, monkeypatch, capsys, command):
    (repo / ".scars" / "config.json").write_text('{"near_miss": {"scars": [1]}}')
    monkeypatch.setattr(clock, "now", lambda: "2026-12-19T10:00:00")
    patch = "*** Begin Patch\n*** Update File: payments/a.py\n@@\n+retry()\n*** End Patch"
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys)
    (firing,) = rows(repo)
    monkeypatch.setattr(clock, "now", lambda: "2026-12-19T10:01:00")
    bash = {"tool_name": "Bash", "tool_input": {"command": command},
            "tool_use_id": "exec-search", "session_id": "session-test", "cwd": str(repo)}
    # The same raw session id on another host must not join the Codex firing.
    feed(monkeypatch, bash)
    assert main(["hook", "precheck-command"]) == 0
    assert capsys.readouterr() == ("", "")
    assert not firing_log.near_miss_path().exists()
    # An argv search term is one argument, even when it contains a space.
    feed(monkeypatch, {**bash, "tool_input": {"command": ["rg", "needle payments/", "docs/"]}})
    assert main(["hook", "codex-pretool"]) == 0
    assert capsys.readouterr() == ("", "")
    assert not firing_log.near_miss_path().exists()
    feed(monkeypatch, bash)
    assert main(["hook", "codex-pretool"]) == 0
    assert capsys.readouterr() == ("", "")
    (check,) = firing_log.read_near_misses(firing_log.near_miss_path())
    assert check["session_key"] == firing["session_key"]
    assert (check["scar_id"], check["grade"], check["seconds_since_firing"]) == (1, "area_check", 60)
    assert rows(repo) == [firing]


def test_codex_pretool_command_uses_codex_runtime_and_edit_id(
        repo, monkeypatch, capsys):
    feed(monkeypatch, {
        "cwd": str(repo),
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_use_id": "exec-command-1",
        "tool_input": {"command": "uv sync"},
    })
    assert main(["hook", "codex-pretool"]) == 0
    assert "Always run uv sync --all-extras" in str(out_json(capsys))
    record = json.loads((repo / "state" / "firing-log.jsonl").read_text())
    assert record["runtime"] == "codex"
    assert record["edit_id"] == "exec-command-1"
    assert record["violation_origin"] == {}


def test_codex_pretool_preserves_global_three_scar_budget(
        repo, monkeypatch, capsys):
    for scar_id in range(3, 7):
        text = FENCE.replace("id: 1", f"id: {scar_id}").replace(
            "Sleep is 7s for vendor window", f"Budget scar {scar_id}")
        (repo / ".scars" / f"{scar_id:04d}-budget.fence.md").write_text(text)
    patch = """*** Begin Patch
*** Update File: payments/a.py
@@
+lower the sleep to 3
*** Update File: payments/b.py
@@
+lower the sleep to 4
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    # #321: both files match the same five scars, so the pre-cap total is the
    # five DISTINCT scars, not ten (one per file).
    assert "3 of 5 matched shown" in ctx
    assert ctx.count("[fence #") == 3


def test_codex_posttool_emits_advisory_violation_and_correlates_log(
        repo, monkeypatch, capsys):
    patch = """*** Begin Patch
*** Update File: payments/retry.py
@@
+time.sleep(3)
*** End Patch"""
    response = "Exit code: 0\nOutput:\nSuccess. Updated the following files:\nM payments/retry.py\n"
    feed(monkeypatch, codex_patch(repo, patch, response, "exec-post-1"))
    assert main(["hook", "codex-posttool"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Sleep is 7s for vendor window" in ctx
    assert "payments/retry.py now contains code" in ctx
    record = json.loads((repo / "state" / "firing-log.jsonl").read_text())
    assert record["runtime"] == "codex"
    assert record["edit_id"] == "exec-post-1"
    assert record["violation_ids"] == [1]
    assert type(record["violation_origin_version"]) is int
    assert record["violation_origin_version"] == 1


SUCCESS = ("Exit code: 0\nOutput:\nSuccess. Updated the following files:\n"
           "M payments/retry.py\n")


def rows(repo):
    path = repo / "state" / "firing-log.jsonl"
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


# --- origin of the additions in an apply_patch (#561) ----------------------

@pytest.mark.parametrize("directive,prior,expected", [
    ("Update File: payments/a.py\n@@\n-old", b"time.sleep(3)\nold", "inherited"),
    ("Update File: payments/a.py\n@@\n-old", b"time.sleep(8)\nold", "introduced"),
    ("Update File: payments/a.py\n@@", None, "introduced"),
    ("Update File: payments/a.py\n@@", b"\xff", "unknown"),
    # A replay can find a file on disk even for an explicit Add (#17).
    ("Add File: payments/a.py", b"time.sleep(3)", "introduced"),
    ("Update File: old.py\n*** Move to: payments/a.py\n@@", b"time.sleep(3)", "inherited"),
    ("Update File: old.py\n*** Move to: payments/a.py\n@@", None, "introduced"),
], ids=["prior-outside-hunk", "new-match", "missing", "unreadable", "add",
        "move-existing", "move-new"])
def test_codex_origin_uses_the_written_target_at_pretool(
        repo, monkeypatch, capsys, directive, prior, expected):
    target = repo / "payments/a.py"
    if prior is not None:
        target.write_bytes(prior)
    if "*** Move to:" in directive:
        (repo / "old.py").write_text("time.sleep(8)" if prior else "time.sleep(3)")
    patch = f"*** Begin Patch\n*** {directive}\n+time.sleep(3)  # sentinel\n*** End Patch"
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys)
    (row,) = rows(repo)
    assert row["target"] == str(target)
    assert row["violation_origin"] == {"1": expected}
    assert "sentinel" not in json.dumps(row)


@pytest.fixture
def origin_calls(monkeypatch):
    calls = []

    def capture(store, firing, rel_path, hits, written, tool_name, *, new_file=False):
        calls.append((rel_path, [s.id for s in hits], written, tool_name, new_file))
        return {str(s.id): "introduced" for s in hits}

    monkeypatch.setattr(codex, "_edit_origins", capture, raising=False)
    return calls


def test_codex_origin_skips_move_sources_and_deletes_but_keeps_their_firings(
        repo, monkeypatch, capsys, origin_calls):
    for sid, directory in [(3, "dest"), (4, "gone")]:
        (repo / ".scars" / f"{sid:04d}-{directory}.fence.md").write_text(
            FENCE.replace("id: 1", f"id: {sid}").replace("payments/", directory + "/"))
    patch = """*** Begin Patch
*** Update File: payments/old.py
*** Move to: dest/new.py
@@
-time.sleep(7)
+time.sleep(3)
*** Delete File: gone/obsolete.py
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys)
    assert origin_calls == [("dest/new.py", [3], "time.sleep(3)", "apply_patch", False)]
    logged = rows(repo)
    assert len(logged) == 3
    assert {r["target"]: r["violation_origin"] for r in logged} == {
        str(repo / "payments/old.py"): {},
        str(repo / "dest/new.py"): {"3": "introduced"},
        str(repo / "gone/obsolete.py"): {},
    }


def test_codex_origin_merges_only_writes_for_the_same_resolved_path(
        repo, monkeypatch, capsys, origin_calls):
    patch = f"""*** Begin Patch
*** Update File: payments/a.py
*** Move to: other.py
@@
+time.sleep(3)
*** Add File: payments/a.py
+time.sleep(4)
*** Update File: {repo / 'payments/a.py'}
@@
 context
-unrelated()
+time.sleep(5)
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys)
    assert origin_calls == [
        ("payments/a.py", [1], "time.sleep(4)\ntime.sleep(5)", "apply_patch", True)]
    (row,) = rows(repo)
    assert row["violation_origin"] == {"1": "introduced"}


def test_codex_origin_does_not_move_a_firing_to_the_destination(
        repo, monkeypatch, capsys, origin_calls):
    """When both names tie, ranking still selects the source for this scar."""
    patch = """*** Begin Patch
*** Update File: payments/old.py
*** Move to: payments/new.py
@@
+time.sleep(3)  # lower the sleep
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys)
    (row,) = rows(repo)
    assert row["target"] == str(repo / "payments/old.py")
    assert row["matched_by"] == {"1": ["path", "content_pattern"]}
    assert row["violation_origin"] == {}
    assert origin_calls == []


def test_codex_origin_only_on_the_selected_precheck_of_a_multi_file_patch(
        repo, monkeypatch, capsys):
    (repo / "payments/a.py").write_text("time.sleep(3)  # vendor")
    (repo / "payments/b.py").write_text("time.sleep(8)  # vendor")
    patch = """*** Begin Patch
*** Update File: payments/a.py
@@
-time.sleep(3)  # vendor
+time.sleep(3)  # note
*** Update File: payments/b.py
@@
-time.sleep(8)  # vendor
+time.sleep(3)  # note
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys)
    feed(monkeypatch, codex_patch(repo, patch, SUCCESS))
    assert main(["hook", "codex-posttool"]) == 0
    assert out_json(capsys)
    pre, first, second = rows(repo)
    assert pre["target"] == first["target"] == str(repo / "payments/a.py")
    assert second["target"] == str(repo / "payments/b.py")
    assert pre["edit_id"] == first["edit_id"] == second["edit_id"]
    assert pre["violation_origin"] == {"1": "inherited"}
    for verdict in (first, second):
        assert verdict["violation_ids"] == [1]
        assert verdict["violation_origin_version"] == 1
        assert "violation_origin" not in verdict
    assert main(["stats", "--json"]) == 0
    report = out_json(capsys)
    assert report["compliance"]["V"] == 1
    assert report["violation_origin"]["per_scar"] == [
        {"repo": str(repo.resolve()), "id": 1, "introduced": 0,
         "inherited": 1, "unknown": 0, "unjoined": 1}]


# --- the clean verdict (#293) ---------------------------------------------

def test_codex_posttool_records_a_verdict_on_a_clean_edit(
        repo, monkeypatch, capsys):
    """#277 on the Codex path. Without a row here, a live hook that found the
    edit clean is byte-identical to a hook that was never installed."""
    patch = """*** Begin Patch
*** Update File: payments/retry.py
@@
+time.sleep(9)
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch, SUCCESS, "exec-clean-1"))
    assert main(["hook", "codex-posttool"]) == 0
    logged = rows(repo)
    assert len(logged) == 1
    assert logged[0]["verdict_observed"] is True
    assert logged[0]["violation_origin_version"] == 1
    assert logged[0]["violation_ids"] == []
    assert logged[0]["verdict_armed_ids"] == [1]
    assert logged[0]["runtime"] == "codex"
    assert logged[0]["edit_id"] == "exec-clean-1"


def test_codex_posttool_writes_nothing_when_no_scar_was_armed(
        repo, monkeypatch, capsys):
    """Volume guard, same as the Claude Code path: a violation was impossible
    on this file, so no verdict is owed and the log must not grow."""
    patch = """*** Begin Patch
*** Add File: docs/notes.md
+hello
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch, SUCCESS, "exec-clean-2"))
    assert main(["hook", "codex-posttool"]) == 0
    assert rows(repo) == []


def test_codex_posttool_violation_row_carries_the_armed_set(
        repo, monkeypatch, capsys):
    """`verdict_armed_ids` claims to name what the writer could have flagged.
    Before #293 the adapter wrote `[]` there on a row that had just found a
    violation, which made the field's own stated invariant false."""
    patch = """*** Begin Patch
*** Update File: payments/retry.py
@@
+time.sleep(3)
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch, SUCCESS, "exec-post-2"))
    assert main(["hook", "codex-posttool"]) == 0
    logged = rows(repo)
    assert logged[0]["violation_ids"] == [1]
    assert logged[0]["verdict_armed_ids"] == [1]


def test_codex_posttool_writes_one_verdict_row_per_armed_target(
        repo, monkeypatch, capsys):
    """apply_patch edits many files at once. A single row would attribute one
    file's verdict to all of them, so the clean path splits per path exactly
    the way the violating path already does."""
    patch = """*** Begin Patch
*** Update File: payments/retry.py
@@
+time.sleep(3)
*** Update File: payments/settle.py
@@
+time.sleep(9)
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch, SUCCESS, "exec-multi-1"))
    assert main(["hook", "codex-posttool"]) == 0
    by_target = {r["target"].split("/")[-1]: r for r in rows(repo)}
    assert set(by_target) == {"retry.py", "settle.py"}
    assert by_target["retry.py"]["violation_ids"] == [1]
    assert by_target["settle.py"]["violation_ids"] == []
    assert by_target["settle.py"]["verdict_observed"] is True
    for record in by_target.values():
        assert record["verdict_armed_ids"] == [1]


def test_codex_clean_edit_leaves_no_unresolved_verdict(
        repo, monkeypatch, capsys):
    """The issue's reproduction, end to end. A healthy Codex install on a
    clean armed edit used to aggregate to posttool_silent=True, so the guard
    built to catch a dead hook fired on a live one."""
    from scar.cli import _aggregate_firings

    patch = """*** Begin Patch
*** Update File: payments/retry.py
@@
+time.sleep(9)
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch, tool_use_id="exec-e2e-1"))
    assert main(["hook", "codex-pretool"]) == 0
    capsys.readouterr()
    feed(monkeypatch, codex_patch(repo, patch, SUCCESS, "exec-e2e-1"))
    assert main(["hook", "codex-posttool"]) == 0
    capsys.readouterr()
    agg = _aggregate_firings(rows(repo))
    assert agg["verdicts_expected"] == 1
    assert agg["verdicts_observed"] == 1
    assert agg["verdicts_unresolved"] == 0
    assert agg["posttool_silent"] is False


def test_codex_posttool_ignores_failed_apply_patch(repo, monkeypatch, capsys):
    patch = """*** Begin Patch
*** Update File: payments/retry.py
@@
+time.sleep(3)
*** End Patch"""
    feed(monkeypatch, codex_patch(repo, patch, "Exit code: 1\nPatch failed"))
    assert main(["hook", "codex-posttool"]) == 0
    assert out_json(capsys) is None


def test_codex_session_notice_does_not_check_claude_install(
        repo, monkeypatch, capsys):
    import scar.installer as installer

    monkeypatch.setattr(installer, "precheck_installed",
                        lambda: pytest.fail("Claude install check must not run"))
    feed(monkeypatch, {"cwd": str(repo), "hook_event_name": "SessionStart"})
    assert main(["hook", "codex-session-notice"]) == 0
    ctx = out_json(capsys)["hookSpecificOutput"]["additionalContext"]
    assert "Relevant scars are injected automatically" in ctx
    assert "NOT installed" not in ctx


def test_codex_hooks_fail_open_on_garbage_stdin(repo, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["hook", "codex-pretool"]) == 0
    assert out_json(capsys) is None
