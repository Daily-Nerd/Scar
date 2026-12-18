"""The writer is the boundary (#532): no command writes or signs a scar that has
a field it could not read. Each refuses with a message and exit 1, never a
traceback, and writes nothing (or, in a batch, reports the refusal per scar)."""
import subprocess

import pytest

from scar import signedpromote
from scar.actor import Actor
from scar.cli import main
from scar.model import UnreadableValue, parse_scar_text
from scar.record import apply_amendment
from scar.store import ScarStore, init_scars

# An active scar whose evidence holds an empty note: it still fires (evidence does
# not block), so every lifecycle command can reach it, and none may rewrite it.
BAD = """\
---
id: 1
type: deadend
title: Tried X, failed
severity: medium
confidence: 0.7
created: 2026-06-10
authors: ["claude-code"]
anchors:
  - path: src/
evidence:
  - commit: abc1234
  - note: ''
status: {status}
---

Why X failed.
"""
CANDIDATE_BAD = BAD.replace("id: 1\n", "").format(status="candidate")
ACTOR = Actor("kibukx", "explicit")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    return tmp_path


def put(repo, name, text):
    p = repo / ".scars" / name
    p.write_text(text)
    return p


def assert_refused(rc, capsys, path, before, needle="cannot be rewritten"):
    out = capsys.readouterr()
    text = out.out + out.err
    assert rc == 1
    assert needle in text and "evidence" in text, text
    assert "Traceback" not in text
    assert path.read_text() == before  # nothing written


def test_to_text_refuses_unreadable_authors():
    """Provenance is not exempt: dropping `authors` on a rewrite is laundering."""
    s = parse_scar_text(BAD.format(status="active").replace(
        'authors: ["claude-code"]', "authors: [unterminated").replace("  - note: ''\n", ""))
    assert "authors" in s.unreadable_fields
    with pytest.raises(UnreadableValue, match="authors"):
        s.to_text()


@pytest.mark.parametrize("argv,status", [
    (["challenge", "1", "--reason", "r", "--reviewer", "rv"], "active"),
    (["archive", "1", "--reason", "r", "--reviewer", "rv"], "active"),
    (["reactivate", "1", "--reason", "r", "--reviewer", "rv"], "challenged"),
])
def test_commands_refuse_unreadable(repo, capsys, argv, status):
    f = put(repo, "0001-x.deadend.md", BAD.format(status=status))
    before = f.read_text()
    assert_refused(main(argv), capsys, f, before)


def test_archive_candidate_refuses_unreadable(repo, capsys):
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE_BAD)
    before = cand.read_text()
    assert_refused(main(["archive", "tried-x", "--reason", "r", "--reviewer", "rv"]),
                   capsys, cand, before)


def test_promote_refuses_unreadable(repo, capsys):
    cand = repo / ".scars" / "candidates" / "tried-x.md"
    cand.write_text(CANDIDATE_BAD)
    before = cand.read_text()
    # lint refuses first (an unreadable evidence is an error); the writer would too
    assert_refused(main(["promote", "tried-x", "--reviewer", "rv"]), capsys, cand, before,
                   needle="refusing to promote")
    assert cand.exists() and not list((repo / ".scars").glob("0*.md"))  # no id used


def test_append_note_refuses_unreadable(repo):
    f = put(repo, "0001-x.deadend.md", BAD.format(status="active"))
    store = ScarStore.discover(repo)
    before = f.read_text()
    with pytest.raises(UnreadableValue):
        store.append_evidence_note(1, "note: more", ACTOR)
    assert f.read_text() == before


# --- amendment: the merge keeps what the reader could not read ---------------

def test_merge_keeps_unreadable_names():
    target = parse_scar_text(BAD.format(status="active"))
    cand = parse_scar_text(BAD.format(status="amendment").replace(
        "id: 1\n", "amends: 1\namends_base: u" + "A" * 46 + "\n").replace(
        "title: Tried X, failed", "title: Tried X, failed harder").replace("  - note: ''\n", ""))
    assert target.unreadable_fields == ["evidence"]
    merged = apply_amendment(target, cand)
    assert merged.unreadable_fields == ["evidence"]  # never laundered by the merge
    with pytest.raises(UnreadableValue):
        merged.to_text()


def test_merge_keeps_the_candidates_unreadable_amendable_field():
    target = parse_scar_text(BAD.format(status="active").replace("  - note: ''\n", ""))
    cand = parse_scar_text(BAD.format(status="amendment").replace(
        "id: 1\n", "amends: 1\namends_base: u" + "A" * 46 + "\nviolation:\n").replace(
        "  - note: ''\n", ""))
    assert "violation" in cand.unreadable_fields
    assert "violation" in apply_amendment(target, cand).unreadable_fields


def test_amendment_repairs_unreadable_field():
    """A value the amendment supplies replaces the unreadable one: the repair path."""
    target = parse_scar_text(BAD.format(status="active").replace("  - note: ''\n", "")
                             .replace("status: active", "violation:\nstatus: active"))
    assert "violation" in target.unreadable_fields
    cand = parse_scar_text(BAD.format(status="amendment").replace(
        "id: 1\n", "amends: 1\namends_base: u" + "A" * 46 + "\n").replace(
        "  - note: ''\n", "").replace("status: amendment", 'violation: "bad_call"\nstatus: amendment'))
    merged = apply_amendment(target, cand)
    assert merged.violation == "bad_call"
    assert "violation" not in merged.unreadable_fields
    assert merged.to_text()  # writable


def test_amend_merge_refuses_a_target_with_an_unreadable_field(repo):
    from scar.record import amendable_hash

    target = put(repo, "0001-x.deadend.md", BAD.format(status="active"))
    base = amendable_hash(parse_scar_text(target.read_text()))
    cand = repo / ".scars" / "candidates" / "amend-1.md"
    cand.write_text(
        f"---\namends: 1\namends_base: {base}\ntype: deadend\ntitle: Tried X, failed harder\n"
        "severity: medium\nconfidence: 0.7\ncreated: 2026-06-11\n"
        'authors: ["claude-code"]\nanchors:\n  - path: src/\nstatus: amendment\n---\n\nMore.\n')
    store = ScarStore.discover(repo)
    before = target.read_text()
    with pytest.raises(ValueError, match="cannot be rewritten"):
        store.prepare_amendment(cand, ACTOR, "2026-12-17")
    assert target.read_text() == before


# --- batches: refusals are reported per scar ---------------------------------

def test_fix_renames_reports_refusal_per_scar(tmp_path, monkeypatch, capsys):
    from test_cli import RENAMED_ORPHAN_SCAR, _git_repo_with_renamed_anchor

    _git_repo_with_renamed_anchor(tmp_path)  # scar 9, fine
    bad = (RENAMED_ORPHAN_SCAR.replace("id: 9", "id: 10")
           .replace("  - commit: abc1234\n", "  - commit: abc1234\n  - note: ''\n"))
    f10 = tmp_path / ".scars" / "0010-renamed.deadend.md"
    f10.write_text(bad)
    monkeypatch.chdir(tmp_path)
    rc = main(["orphan", "--fix-renames"])
    out = capsys.readouterr()
    text = out.out + out.err
    assert rc == 1
    assert "fixed [#9]" in text
    assert "refused [#10]" in text and "cannot be rewritten" in text
    assert f10.read_text() == bad
    assert parse_scar_text((tmp_path / ".scars" / "0009-renamed.deadend.md").read_text()
                           ).path_anchors == ["src/new_home.py"]


def test_reanchor_apply_reports_refusal_per_scar(tmp_path, monkeypatch, capsys):
    from test_cli import _git, _init_bare_git, _pad, _reanchor_scar

    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("b"))
    f = tmp_path / ".scars" / "0024-moved.deadend.md"
    bad = _reanchor_scar(id=24, path_anchors=["src/old_module.py"]).replace(
        "  - commit: abc1234\n", "  - commit: abc1234\n  - note: ''\n")
    f.write_text(bad)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "move + add scar")
    monkeypatch.chdir(tmp_path)
    rc = main(["reanchor", "--apply", "--id", "24"])
    out = capsys.readouterr()
    text = out.out + out.err
    assert rc == 1
    assert "refused [#24]" in text and "cannot be rewritten" in text
    assert f.read_text() == bad


# --- signing ------------------------------------------------------------------

def test_sign_refuses_unreadable(repo):
    scar = parse_scar_text(BAD.format(status="active"))
    store = ScarStore.discover(repo)
    with pytest.raises(signedpromote.SignedPromoteError, match="cannot be rewritten"):
        signedpromote.sign_record(store, scar, "org", "0001-x.deadend.md")
    text = BAD.format(status="active")
    with pytest.raises(signedpromote.SignedPromoteError, match="cannot be rewritten"):
        signedpromote.new_record_checks(store, "org", repo / "x.md", text, {})


def test_sign_refuses_an_empty_required_field(repo):
    scar = parse_scar_text(BAD.format(status="active").replace("  - note: ''\n", "")
                           .replace("title: Tried X, failed", "title:"))
    store = ScarStore.discover(repo)
    with pytest.raises(signedpromote.SignedPromoteError, match="title"):
        signedpromote.sign_record(store, scar, "org", "0001-x.deadend.md")
