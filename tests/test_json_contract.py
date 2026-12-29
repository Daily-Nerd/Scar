"""The `--json` stability contract (SPEC §9).

These payloads are consumed from OUTSIDE this repo — an agent runtime, or a
sibling project probing `scar` as an optional external binary. SPEC §9 promises
a set of keys per subcommand; this file is the gate that makes the promise
enforceable rather than aspirational.

Two deliberate design choices:

1. Every key assertion is a SUBSET check, never equality. SPEC §9.1 says new
   keys may appear in any release and consumers must ignore unknown ones.
   Asserting an exact key set would make every additive change look breaking,
   which would train people to edit this file instead of reading it.

2. `test_spec_documents_every_json_subcommand` compares the SPEC table against
   the actual argparse surface. Adding `--json` to a tenth command without
   documenting it is the realistic drift, and nothing else in the suite
   catches it.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from scar.cli import main
from scar.store import init_scars

ROOT = Path(__file__).resolve().parent.parent

# SPEC §9.3. Keys promised on every successful --json run of each command.
GUARANTEED: dict[str, set[str]] = {
    "lint": {"files", "findings", "failed", "orphans", "partial_rot",
             "symbol_drift", "revivals", "reverse_hints",
             "unreachable_evidence", "shallow_clone", "symbols_unchecked",
             "gates_refused",
             "review_due"},
    "status": {"scars_dir", "active", "challenged", "candidates", "review_due",
               "orphan_detected", "orphaned", "partial_rot", "broken", "counts"},
    "check": {"paths", "scars"},
    "sweep": {"files", "skipped", "scars", "hits"},
    "why": {"path", "records"},
    "stats": {"repo", "total_firings", "per_scar", "most_fired", "last_fired",
              "never_fired", "demotions", "edits_observed", "injection_rate",
              "retrieval_misses", "instrument_disconnected",
              "last_fired_age_days", "armed_firings", "armed_unknown",
              "violation_evidence_summarized", "violation_evidence_unknown",
              "advisories", "compliance", "rollup"},
    "gc": {"removed_markers", "dropped_firings", "dry_run", "candidates",
           "fp_log", "folded_firings", "rollup_unreadable", "log_busy"},
    "orphan": {"orphan_detected", "partial_rot"},
    "reanchor": {"proposals", "pattern_diagnostics"},
    "resign": {"signed", "id"},
    # `message` is deliberately NOT here: it is added only on triggered: true
    # (see test_draft_check_message_is_conditional_on_triggered).
    "draft-check": {"triggered", "revert_language", "revert_commits",
                    "reset_hard", "churn"},
}

# Argv that reaches each command's --json path. `gc` is the only mutating one
# in the set, so the contract's observation mode is --dry-run (SPEC §9.3).
ARGV: dict[str, list[str]] = {
    "lint": ["lint", "--json"],
    "status": ["status", "--json"],
    "check": ["check", "src/", "--json"],
    "sweep": ["sweep", "--json"],
    "why": ["why", "src/", "--json"],
    "stats": ["stats", "--json"],
    "gc": ["gc", "--dry-run", "--json"],
    "orphan": ["orphan", "--json"],
    "reanchor": ["reanchor", "--json"],
    "draft-check": ["draft-check", "--json"],
    # The fixture names no org, so this is the refusal shape; the keys below
    # are on every run, signed or refused.
    "resign": ["resign", "--id", "1", "--json"],
}

# SPEC §9.3, right-hand column: keys promised on each object inside a list.
ITEM_KEYS: dict[tuple[str, str], set[str]] = {
    ("lint", "findings"): {"file", "level", "message"},
    ("status", "active"): {"id", "type", "severity", "title"},
    ("check", "scars"): {"id", "type", "severity", "confidence", "status",
                         "title", "body"},
    ("sweep", "hits"): {"id", "type", "severity", "title", "source", "path",
                        "line", "excerpt"},
    ("why", "records"): {"id", "type", "status", "title", "file", "body"},
    ("stats", "per_scar"): {"id", "count", "armed_firings", "armed_unknown",
                            "violations", "violations_unmatched", "last_fired",
                            "counted_since"},
    ("gc", "candidates"): {"name", "age_days"},
}

NESTED_OBJECTS: dict[tuple[str, str], set[str]] = {
    ("status", "counts"): {"active", "candidates", "orphan_detected",
                           "orphaned", "partial_rot", "broken"},
    ("gc", "fp_log"): {"present", "size", "lines", "path", "legacy"},
    ("stats", "rollup"): {"firings", "left_out", "left_out_violations",
                          "counted_since", "through", "unreadable"},
    ("stats", "compliance"): {"F", "V", "rate", "violations_unmatched",
                              "verdicts_expected", "verdicts_observed",
                              "verdicts_resolved", "verdict_completeness",
                              "top_scar"},
}


def _active_scar(id: int, title: str) -> str:
    return (
        f"---\nid: {id}\ntype: deadend\ntitle: {title}\nseverity: medium\n"
        f"confidence: 0.7\ncreated: 2026-06-10\nauthors: [k]\nanchors:\n"
        f"  - path: src/\nevidence:\n  - commit: abc1234\nstatus: active\n---\n\nBody.\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repo populated so that EVERY array carrying promised item keys is
    non-empty.

    This matters more than it looks. An item-key assertion that skips on an
    empty list is a contract clause nothing enforces, so the fixture plants a
    lint finding, a stale candidate and firing-log rows on purpose.
    """
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)

    (tmp_path / ".scars" / "0001-a.deadend.md").write_text(
        _active_scar(1, "Scar one"), encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "thing.py").write_text("x = 1\n", encoding="utf-8")

    # lint.findings[] — a candidate with no YAML frontmatter is exactly the
    # failure the store cannot parse, so lint has something to report.
    candidates = tmp_path / ".scars" / "candidates"
    candidates.mkdir(parents=True, exist_ok=True)
    (candidates / "broken.md").write_text(
        "no frontmatter here, just prose\n", encoding="utf-8")

    # stats.per_scar[] — firing rows for the scar planted above.
    state = tmp_path / "state"
    monkeypatch.setenv("SCAR_STATE_DIR", str(state))
    state.mkdir(parents=True, exist_ok=True)
    with (state / "firing-log.jsonl").open("w", encoding="utf-8") as fh:
        for ts in ("2026-06-10T10:00:00", "2026-06-11T09:00:00"):
            fh.write(json.dumps({"ts": ts, "repo": str(tmp_path),
                                 "target": "src/thing.py", "scar_ids": [1],
                                 "count": 1}) + "\n")

    # gc.candidates[] — gc REPORTS on repo-side candidates, never writes them.
    return tmp_path


def _payload(command: str, capsys) -> dict:
    assert main(ARGV[command]) in (0, 1), f"{command} --json did not complete"
    out = capsys.readouterr().out
    return json.loads(out)


@pytest.mark.parametrize("command", sorted(GUARANTEED))
def test_guaranteed_top_level_keys_are_present(command, repo, capsys):
    """SPEC §9.3. Subset, not equality — extra keys are additive and allowed."""
    data = _payload(command, capsys)
    missing = GUARANTEED[command] - set(data)
    assert not missing, f"scar {command} --json dropped promised keys: {sorted(missing)}"


@pytest.mark.parametrize("command,key", sorted(ITEM_KEYS))
def test_guaranteed_list_item_keys_are_present(command, key, repo, capsys):
    data = _payload(command, capsys)
    items = data.get(key) or []
    if not items:
        pytest.skip(f"{command}.{key} is empty in this fixture")
    missing = ITEM_KEYS[(command, key)] - set(items[0])
    assert not missing, f"{command}.{key}[] dropped promised keys: {sorted(missing)}"


@pytest.mark.parametrize("command,key", sorted(NESTED_OBJECTS))
def test_guaranteed_nested_object_keys_are_present(command, key, repo, capsys):
    data = _payload(command, capsys)
    missing = NESTED_OBJECTS[(command, key)] - set(data[key])
    assert not missing, f"{command}.{key} dropped promised keys: {sorted(missing)}"


# --- §9.2: null means refused, not zero -----------------------------------

def test_injection_rate_is_null_not_zero_without_zero_hit_logging(repo, capsys):
    """SPEC §9.2. Without SCAR_LOG_ZERO_HITS the log holds only edits that
    matched, so a ratio would be 100% by construction (#217). The contract is
    that the field is None — a consumer coercing it to 0 (or reading a
    flattering 1.0) publishes a number the data cannot support.
    """
    data = _payload("stats", capsys)
    assert data["injection_rate"] is None


def test_per_scar_violations_is_null_not_zero_without_an_armed_firing(repo, capsys):
    """SPEC §9.2. The fixture rows carry no `armed_ids`, so nothing about
    them could be judged."""
    (entry,) = _payload("stats", capsys)["per_scar"]
    assert entry["armed_firings"] == 0
    assert entry["violations"] is None


def test_retrieval_misses_is_nullable_and_a_floor_not_a_rate(repo, capsys):
    """SPEC §9.2. `retrieval_misses` is either an int floor or None; it is
    never a percentage, and None is a refusal rather than a zero.
    """
    data = _payload("stats", capsys)
    assert data["retrieval_misses"] is None or isinstance(
        data["retrieval_misses"], int)
    assert not isinstance(data["retrieval_misses"], float)


def test_instrument_disconnected_false_does_not_imply_measurable(repo, capsys):
    """SPEC §9.2. `false` reports 'no observed impossibility', never a health
    certificate — and specifically it does NOT license reading the metrics.

    Pinned as the coexistence: the flag is `false` here while
    `injection_rate` is still refused. A consumer that gates on
    `not instrument_disconnected` and then trusts the rate would read a
    number the data cannot support.
    """
    data = _payload("stats", capsys)
    assert data["instrument_disconnected"] is False
    assert data["injection_rate"] is None


def test_draft_check_message_is_conditional_on_triggered(repo, capsys):
    """SPEC §9.3. `message` exists only when there is a verdict to carry.

    Written after the first draft of this contract promised `message`
    unconditionally — it was read off a live run that happened to be
    triggered, and a fresh repo is not. Pinned so the conditionality is a
    stated part of the contract rather than a surprise at the consumer.
    """
    data = _payload("draft-check", capsys)
    assert isinstance(data["triggered"], bool)
    if data["triggered"]:
        assert isinstance(data["message"], str)
    else:
        assert "message" not in data


def test_stats_window_key_is_conditional_on_the_window_flags(repo, capsys):
    """SPEC §9.3. `window` appears only when --since/--until is given.

    Same shape as draft-check.message: a key that exists only when there is
    something for it to say. Pinned so it is never promoted to unconditional,
    which would make an unwindowed run look windowed.
    """
    assert "window" not in _payload("stats", capsys)
    assert main(["stats", "--since", "2020-01-01", "--json"]) == 0
    windowed = json.loads(capsys.readouterr().out)
    assert set(windowed["window"]) >= {"since", "until", "excluded_undated"}


def test_gc_dry_run_echoes_the_mode_it_ran_in(repo, capsys):
    """SPEC §9.3. `gc` mutates; an observer passes --dry-run and needs the
    payload to confirm which mode actually ran.
    """
    data = _payload("gc", capsys)
    assert data["dry_run"] is True


# --- drift gate ------------------------------------------------------------

def _json_subcommands_from_cli() -> set[str]:
    """Top-level subcommands whose parser declares --json."""
    src = (ROOT / "src" / "scar" / "cli.py").read_text(encoding="utf-8")
    hits = [(m.start(), m.group(1))
            for m in re.finditer(r'_add\(\s*sub,\s*"([a-z][a-z-]*)"', src)]
    found = set()
    for i, (pos, name) in enumerate(hits):
        end = hits[i + 1][0] if i + 1 < len(hits) else len(src)
        if '"--json"' in src[pos:end]:
            found.add(name)
    return found


def _json_subcommands_from_spec() -> set[str]:
    """Command names in the SPEC §9.3 guaranteed-keys table."""
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = spec.split("### 9.3 Guaranteed keys", 1)[-1].split("\n### ", 1)[0]
    return set(re.findall(r"^\|\s*`([a-z][a-z-]*)`\s*\|", section, re.MULTILINE))


def test_spec_documents_every_json_subcommand():
    """A tenth `--json` command added without a SPEC §9.3 row is the realistic
    drift, and it silently ships an unpromised surface that consumers will
    nonetheless parse. Fail loudly instead.
    """
    assert _json_subcommands_from_cli() == _json_subcommands_from_spec()


def test_contract_table_matches_the_documented_commands():
    """This file and SPEC §9.3 must describe the same set of commands."""
    assert set(GUARANTEED) == _json_subcommands_from_spec()


def test_sweep_hit_item_keys_are_present(repo, capsys):
    """The shared fixture's scar has no `violation:`, so sweep.hits is empty
    there and the ITEM_KEYS clause would skip. Plant a hit so it is enforced."""
    (repo / ".scars" / "0002-v.fence.md").write_text(
        _active_scar(2, "Scar two").replace(
            "status: active", 'violation: "x = 1"\nstatus: active'),
        encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    data = _payload("sweep", capsys)
    assert data["hits"], "fixture should produce a hit"
    missing = ITEM_KEYS[("sweep", "hits")] - set(data["hits"][0])
    assert not missing, f"sweep.hits[] dropped promised keys: {sorted(missing)}"


def test_orphan_fix_renames_item_keys_and_types(tmp_path, monkeypatch, capsys):
    """SPEC §9.3: `fixed[]` carries `signed`, `refused[]` carries `touch_spent`
    (#434). The repo has no org, so its signed scar is the refused entry."""
    from test_cli import _git_repo_with_renamed_anchor
    from test_write_gate_cli import extra_renamed_scar
    _git_repo_with_renamed_anchor(tmp_path)
    extra_renamed_scar(tmp_path, 10, signed=True)
    monkeypatch.chdir(tmp_path)
    assert main(["orphan", "--fix-renames", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert {"fixed", "skipped", "refused"} <= set(data)
    (fixed,) = data["fixed"]
    assert {"scar_id", "renamed", "signed"} <= set(fixed)
    assert isinstance(fixed["scar_id"], int) and isinstance(fixed["renamed"], dict)
    assert fixed["signed"] is False
    (refused,) = data["refused"]
    assert {"scar_id", "reason", "touch_spent"} <= set(refused)
    assert isinstance(refused["reason"], str) and refused["touch_spent"] is False


def test_reanchor_apply_item_keys_and_types(tmp_path, monkeypatch, capsys):
    from test_write_gate_cli import _moved_module_repo
    _moved_module_repo(tmp_path, 24, signed=False)
    monkeypatch.chdir(tmp_path)
    assert main(["reanchor", "--apply", "--id", "24", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {"fixed", "skipped", "refused"} <= set(data)
    (fixed,) = data["fixed"]
    assert {"anchor_kind", "dead_anchor", "proposed_anchor", "signed"} <= set(fixed)
    assert fixed["signed"] is False
    signed_repo = tmp_path / "again"
    signed_repo.mkdir()
    _moved_module_repo(signed_repo, 24, signed=True)
    monkeypatch.chdir(signed_repo)
    assert main(["reanchor", "--apply", "--id", "24", "--json"]) == 1
    (refused,) = json.loads(capsys.readouterr().out)["refused"]
    assert {"scar_id", "reason", "touch_spent"} <= set(refused)
    assert isinstance(refused["scar_id"], int) and refused["touch_spent"] is False


# SPEC §9.3 draft-check: the keys of EVERY path, not just the one the shared
# fixture happens to reach. A skip object carries `triggered` (null when no
# verdict was computed) and `reason` only; counts exist only when something
# was analyzed. Equality on purpose: "counts absent when nothing was
# analyzed" is a stated part of the contract.
_COUNTS = {"revert_language", "revert_commits", "reset_hard", "churn"}


def _run(work, *args):
    subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True)


def _draft_world(case, tmp_path, monkeypatch):
    from scar import draftcheck
    monkeypatch.setenv("SCAR_STATE_DIR", str(tmp_path / "state"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    argv = ["draft-check", "--json"]
    if case == "not_git_repo":
        return argv
    _run(work, "init", "-q")
    _run(work, "config", "user.email", "t@t.t")
    _run(work, "config", "user.name", "t")
    if case != "no_store":
        init_scars(work)
    (work / "a.py").write_text("1")
    _run(work, "add", "-A")
    _run(work, "commit", "-q", "-m",
         "add a thing" if case == "not_triggered" else "revert the auth change")

    def boom(*a, **k):
        raise RuntimeError("x")
    if case == "throttled":
        monkeypatch.setattr(draftcheck, "is_throttled", lambda *a, **k: True)
        argv.append("--from-hook")
    elif case == "error_before_verdict":
        monkeypatch.setattr(draftcheck, "analyze", boom)
    elif case == "error_after_verdict":
        monkeypatch.setattr(draftcheck, "contract_text", boom)
    return argv


DRAFT_CHECK_PATH_KEYS = {
    "not_git_repo": {"triggered", "reason"},
    "throttled": {"triggered", "reason"},
    "error_before_verdict": {"triggered", "reason"},
    "no_store": {"triggered", "reason"} | _COUNTS,
    "error_after_verdict": {"triggered", "reason"} | _COUNTS,
    "not_triggered": {"triggered"} | _COUNTS,
    "triggered": {"triggered", "message"} | _COUNTS,
}


@pytest.mark.parametrize("case", sorted(DRAFT_CHECK_PATH_KEYS))
def test_draft_check_keys_on_every_path(case, tmp_path, monkeypatch, capsys):
    argv = _draft_world(case, tmp_path, monkeypatch)
    assert main(argv) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) == DRAFT_CHECK_PATH_KEYS[case]
    if case in ("not_git_repo", "throttled", "error_before_verdict"):
        assert data["triggered"] is None      # no verdict: never a confident false
    else:
        assert isinstance(data["triggered"], bool)
        assert all(isinstance(data[k], int) for k in _COUNTS)
    if "reason" in data:
        assert data["reason"] in {"not_git_repo", "throttled", "no_store", "error"}


# -- amendments (#528): an additive, non-guaranteed key ----------------------


def _amendment_candidate(repo, name, base, *, amends="1", title="Scar one, amended"):
    (repo / ".scars" / "candidates" / name).write_text(
        f"---\namends: {amends}\namends_base: {base}\ntype: deadend\ntitle: {title}\n"
        "severity: medium\nconfidence: 0.7\ncreated: 2026-06-11\nauthors: [k]\n"
        "anchors:\n  - path: src/\nstatus: amendment\n---\n\nA better body.\n",
        encoding="utf-8")


def test_lint_json_amendments_key(repo, capsys):
    from scar.model import parse_scar_text
    from scar.record import amendable_hash
    base = amendable_hash(parse_scar_text(
        (repo / ".scars" / "0001-a.deadend.md").read_text(encoding="utf-8")))
    _amendment_candidate(repo, "amend-1-pending.md", base)
    _amendment_candidate(repo, "amend-1-stale.md", "u" + "Z" * 46, title="Another")
    _amendment_candidate(repo, "amend-9-missing.md", base, amends="9")
    _amendment_candidate(repo, "amend-abc-bad.md", base, amends="abc")
    assert main(["lint", "--json"]) == 1
    rows = {r["candidate"]: r for r in json.loads(capsys.readouterr().out)["amendments"]}
    assert rows[".scars/candidates/amend-1-pending.md"] == {
        "candidate": ".scars/candidates/amend-1-pending.md", "target_id": 1,
        "target_file": ".scars/0001-a.deadend.md", "stale": False}
    assert rows[".scars/candidates/amend-1-stale.md"]["stale"] is True
    missing = rows[".scars/candidates/amend-9-missing.md"]
    assert missing["target_id"] == 9 and missing["target_file"] is None
    assert ".scars/candidates/amend-abc-bad.md" not in rows


def test_lint_stale_amendment_is_a_warning_not_a_failure(repo, capsys):
    (repo / ".scars" / "candidates" / "broken.md").unlink()
    _amendment_candidate(repo, "amend-1-stale.md", "u" + "Z" * 46)
    assert main(["lint", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert any(f["level"] == "warning" and "scar amend 1" in f["message"]
               for f in data["findings"])
    assert data["failed"] == 0


def test_lint_error_amendment_fails_the_run(repo, capsys):
    (repo / ".scars" / "candidates" / "broken.md").unlink()
    _amendment_candidate(repo, "amend-9-missing.md", "u" + "Z" * 46, amends="9")
    assert main(["lint", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert ".scars/candidates/amend-9-missing.md" in data["failed_files"]


def test_guaranteed_keys_unchanged_with_amendments(repo, capsys):
    _amendment_candidate(repo, "amend-1-x.md", "u" + "Z" * 46)
    assert main(ARGV["lint"]) in (0, 1)
    assert GUARANTEED["lint"] <= set(json.loads(capsys.readouterr().out))


def test_status_counts_candidates_includes_amendment(repo, capsys):
    _amendment_candidate(repo, "amend-1-x.md", "u" + "Z" * 46)
    assert main(ARGV["status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "amend-1-x.md" in data["candidates"]
    assert data["counts"]["candidates"] == len(data["candidates"])
