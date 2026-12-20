"""One reader for scar files (#439).

Every scar path in the store is either read or reported as unreadable, never
dropped without a word and never a crash. A file that is not valid UTF-8 is an
unparseable scar, the same as one with no frontmatter.
"""
import ast
import os
from scar.actor import Actor
import json
import subprocess
from pathlib import Path

import pytest

from scar import renames
from scar.cli import main
from scar.model import ParseError
from scar.store import ScarStore, init_scars, read_scar, read_scar_text, write_active_scar

SRC = Path(__file__).resolve().parent.parent / "src" / "scar"

GOOD = """\
---
id: 1
type: fence
title: Good
severity: low
confidence: 0.5
created: 2026-11-01
authors: ["claude-code"]
promoted_by: kibukx
anchors:
  - path: src/x.py
status: active
---

Body.
"""

BAD_BYTES = b"\xff\xfe---\ntitle: nope\n---\n"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    return tmp_path


def _bad(repo, name="0002-bad.fence.md"):
    path = repo / ".scars" / name
    path.write_bytes(BAD_BYTES)
    return path


# ---------------------------------------------------------------------------
# The reader itself
# ---------------------------------------------------------------------------


def test_read_scar_text_turns_a_decode_failure_into_a_parse_error(tmp_path):
    path = tmp_path / "x.md"
    path.write_bytes(BAD_BYTES)
    with pytest.raises(ParseError, match="not valid UTF-8"):
        read_scar_text(path)


def test_read_scar_text_leaves_a_missing_file_an_oserror(tmp_path):
    with pytest.raises(OSError):
        read_scar_text(tmp_path / "absent.md")


def test_read_scar_text_translates_newlines_unless_asked_to_keep_them(tmp_path):
    path = tmp_path / "x.md"
    path.write_bytes(b"a\r\nb\r\n")
    assert read_scar_text(path) == "a\nb\n"
    assert read_scar_text(path, keep_newlines=True) == "a\r\nb\r\n"


def test_read_scar_parses_and_raises_parse_error_for_both_failures(tmp_path):
    good = tmp_path / "g.md"
    good.write_text(GOOD, encoding="utf-8")
    assert read_scar(good).title == "Good"
    for content in (b"no frontmatter\n", BAD_BYTES):
        bad = tmp_path / "b.md"
        bad.write_bytes(content)
        with pytest.raises(ParseError):
            read_scar(bad)


# ---------------------------------------------------------------------------
# An undecodable file shows up wherever an unparseable one does
# ---------------------------------------------------------------------------


def test_undecodable_scar_is_reported_as_broken_everywhere(repo, capsys):
    (repo / ".scars" / "0001-good.fence.md").write_text(GOOD, encoding="utf-8")
    bad = _bad(repo)
    store = ScarStore.discover(repo)

    assert store.broken() == [bad]
    firing, broken = store.scan()
    assert [s.id for _f, s in firing] == [1] and broken == [bad]
    assert [f for f, _s in store.parsed()] == [repo / ".scars" / "0001-good.fence.md"]

    assert main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["broken"] == [bad.name]

    assert main(["lint", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    errors = [f for f in findings if bad.name in f["file"] and f["level"] == "error"]
    assert errors and "not valid UTF-8" in errors[0]["message"]

    assert main(["inject", "--path", "src/x.py", "--content", ""]) == 0
    assert bad.name in capsys.readouterr().out


def test_an_undecodable_candidate_is_pending_and_a_lint_error(repo, capsys):
    cand = repo / ".scars" / "candidates" / "x.md"
    cand.write_bytes(BAD_BYTES)
    store = ScarStore.discover(repo)
    assert store.pending_candidates() == [cand]
    assert main(["lint"]) == 1
    assert "not valid UTF-8" in capsys.readouterr().out


def test_an_undecodable_candidate_is_refused_by_promote_not_a_crash(repo):
    cand = repo / ".scars" / "candidates" / "x.md"
    cand.write_bytes(BAD_BYTES)
    store = ScarStore.discover(repo)
    with pytest.raises(ValueError, match="not valid UTF-8"):
        store.check_promotable(cand)


def test_next_id_ignores_an_undecodable_file(repo):
    _bad(repo, "0007-bad.fence.md")
    assert ScarStore.discover(repo).next_id() == 1


def test_write_gate_overwrites_an_undecodable_file_like_an_unparseable_one(repo):
    bad = _bad(repo, "0001-bad.fence.md")
    write_active_scar(bad, GOOD)
    assert bad.read_text(encoding="utf-8") == GOOD


def test_apply_anchor_rewrites_on_an_undecodable_file_raises_parse_error(repo):
    bad = _bad(repo, "0001-bad.fence.md")
    with pytest.raises(ParseError):
        renames.apply_anchor_rewrites(bad, [("path", "a", "b", "note: x")], Actor("t", "explicit"))


# ---------------------------------------------------------------------------
# Structure: no second owner of the read
# ---------------------------------------------------------------------------

# (module, function) pairs that read a file which is NOT a scar file, grouped by
# what they read. A new entry needs a reason a reviewer accepts: a scar path
# read anywhere else reintroduces the crash.
NON_SCAR_READS = {
    # source files being matched, traced or fingerprinted
    ("match", "_read_source_cached"), ("orphan", "build_repo_context"),
    ("orphan", "detect_symbol_drift"), ("reanchor", "trace_dead_path"),
    ("reanchor", "dead_symbol_anchors"), ("reanchor", "trace_dead_symbol"),
    # a --diff file the user names, and the labels file
    ("cli", "_cmd_check"), ("cli", "_cmd_inject"), ("cli", "_load_labels"),
    # machine-local state: firing log, hook failures, fire state, config
    ("cascade", "_load_fire_state"),
    ("hooks", "_migrate_drafter_state"),
    ("config", "load"),
    # host settings, git hooks and codex config the installer edits
    ("hosts", "claude_plugin_enabled"), ("installer", "load_settings"),
    ("installer", "git_hook_install"), ("installer", "git_hook_uninstall"),
    ("installer", "git_hook_status"), ("installer", "_load_cascade_config"),
    ("installer", "_codex_plugin_hooks_silenced"),
    ("installer", "codex_plugin_channels"), ("installer", "_load_codex_config"),
    # the packaged skill text
    ("agent", "skill"),
}
READ_ATTRS = {"read_text", "read_bytes"}


def _read_sites():
    sites = []
    for path in sorted(SRC.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in READ_ATTRS):
                    sites.append((path.stem, fn.name, node.lineno))
    return sites


def test_every_scar_path_read_goes_through_the_one_reader():
    """No module calls read_text or read_bytes on a scar path: they call
    store.read_scar_text / read_scar. Every other read in src/scar is on the
    allowlist above, and the allowlist holds no stale entry."""
    sites = {(module, func) for module, func, _l in _read_sites()}
    offenders = sorted(sites - NON_SCAR_READS - {("store", "read_scar_text")})
    assert offenders == []
    assert sorted(NON_SCAR_READS - sites) == []


def test_the_reader_is_the_only_read_in_store():
    assert [fn for module, fn, _l in _read_sites() if module == "store"] == [
        "read_scar_text"]


def test_holdout_key_has_one_reader():
    """Only firing_log interprets raw precheck assignments. Config owns opt-in."""
    sites = []
    for path in sorted(SRC.glob("*.py")):
        if path.stem == "config":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "get" and node.args
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value == "holdout"):
                sites.append(path.stem)
    assert sites == ["firing_log"]


# ---------------------------------------------------------------------------
# A file that cannot be opened is reported like one that cannot be parsed (#501)
# ---------------------------------------------------------------------------


@pytest.fixture
def locked(repo):
    """A scar file next to a good one that this process cannot open."""
    # review_after in the past gives the good scar a warning of its own, so a
    # test can tell "lint evaluated it" from "lint never looked".
    (repo / ".scars" / "0001-good.fence.md").write_text(
        GOOD.replace("status: active", "status: active\nreview_after: 2020-01-01"),
        encoding="utf-8")
    path = repo / ".scars" / "0002-locked.fence.md"
    path.write_text(GOOD.replace("id: 1", "id: 2"), encoding="utf-8")
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("this process can read a mode 000 file (running as root)")
        yield path
    finally:
        path.chmod(0o644)


def test_an_unopenable_scar_is_a_per_file_lint_error_and_hides_nothing(locked, capsys):
    assert main(["lint", "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    errors = [f for f in findings if locked.name in f["file"] and f["level"] == "error"]
    assert len(errors) == 1 and "Permission denied" in errors[0]["message"]
    # the readable scar was still evaluated: its own review_after warning is there
    good = [f for f in findings if "0001-good" in f["file"]]
    assert any("review_after" in f["message"] for f in good)
    assert not [f for f in good if f["level"] == "error"]


def test_an_unopenable_candidate_is_a_per_file_lint_error(repo, capsys):
    cand = repo / ".scars" / "candidates" / "x.md"
    cand.write_text(GOOD, encoding="utf-8")
    cand.chmod(0)
    try:
        if os.access(cand, os.R_OK):
            pytest.skip("this process can read a mode 000 file (running as root)")
        assert main(["lint"]) == 1
        assert "Permission denied" in capsys.readouterr().out
    finally:
        cand.chmod(0o644)


def test_an_unopenable_scar_is_broken_for_the_hooks_too(locked):
    store = ScarStore.discover(locked.parent.parent)
    assert store.broken() == [locked]
    firing, broken = store.scan()
    assert [s.id for _f, s in firing] == [1] and broken == [locked]


def test_the_inject_hook_names_an_unopenable_scar(locked, capsys):
    assert main(["inject", "--path", "src/x.py", "--content", ""]) == 0
    assert locked.name in capsys.readouterr().out


def test_promote_refuses_an_unopenable_candidate_instead_of_a_traceback(repo, capsys):
    cand = repo / ".scars" / "candidates" / "x.md"
    cand.write_text(GOOD, encoding="utf-8")
    cand.chmod(0)
    try:
        if os.access(cand, os.R_OK):
            pytest.skip("this process can read a mode 000 file (running as root)")
        assert main(["promote", str(cand)]) == 1
        assert "cannot read the file" in capsys.readouterr().out
    finally:
        cand.chmod(0o644)
    assert not list((repo / ".scars").glob("0*-*.md"))


def test_status_says_an_unopenable_scar_is_unreadable(locked, capsys):
    main(["status"])
    out = capsys.readouterr().out
    assert "unparseable or unreadable (can NEVER fire)" in out
    assert locked.name in out


# Functions that call the reader and let an OSError out on purpose. Each acts
# on a file it has just read through the store (so it was readable a moment
# ago) or writes through the signing path, where a failed read must stop the
# act loudly. Every OTHER caller must catch OSError where it reads, so a new
# caller cannot bring the traceback back (#501).
RAW_OSERROR_READERS = {
    ("store", "read_scar"),               # the reader itself
    ("store", "_check_rewrite"),          # write gate (write_active_scar, check_active_rewrite): reads the file it is about to replace
    ("store", "append_evidence_note"),            # file came from parsed(), readable a moment ago
    ("store", "prepare_promotion"),       # runs check_promotable first, which refuses
    ("store", "prepare_amendment"),       # target came from parsed(); the CLI turns an OSError into a refusal before any write
    ("store", "ensure_unchanged"),         # the re-read guard: an unreadable target must stop the write; the batch and _amend_one report it
    ("renames", "apply_anchor_rewrites"),  # callers pass paths taken from parsed()
    ("signedpromote", "resign_preflight"),  # signing path: unreadable stops the touch
    ("signedpromote", "resign_one"),
    ("cli", "_promote_one"),              # re-reads the file it just wrote
    ("cli", "_act_followup"),             # re-reads the file a status change just wrote
    ("cli", "_orphan_fix_renames"),       # scar came from parsed(); signed re-read
    ("cli", "_reanchor_apply"),            # same: scar came from parsed()
}
SCAR_READERS = {"read_scar", "read_scar_text"}


def _guarded(tree):
    """Calls to the scar readers, with whether an enclosing try catches OSError."""
    out = []

    def visit(node, guarded, fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", None)
            if name in SCAR_READERS:
                out.append((fn, node.lineno, guarded))
        if isinstance(node, ast.Try):
            catches = any(
                h.type is None or any(
                    getattr(t, "id", None) in {"OSError", "Exception", "BaseException"}
                    for t in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]))
                for h in node.handlers)
            for child in node.body:
                visit(child, guarded or catches, fn)
            for part in (node.handlers, node.orelse, node.finalbody):
                for child in part:
                    visit(child, guarded, fn)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, guarded, fn)

    visit(tree, False, None)
    return out


def test_every_scar_reader_call_catches_oserror_or_is_on_the_raw_list():
    seen = set()
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        for fn, line, guarded in _guarded(ast.parse(path.read_text(encoding="utf-8"))):
            if guarded:
                continue
            seen.add((path.stem, fn))
            if (path.stem, fn) not in RAW_OSERROR_READERS:
                offenders.append(f"{path.name}:{line} in {fn}()")
    assert offenders == []
    assert sorted(RAW_OSERROR_READERS - seen) == []
