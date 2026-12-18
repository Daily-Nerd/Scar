"""Every write that changes a scar's status or record says who did it (#442).

One module decides who "who" is (scar.actor); the store's write path refuses a
status or record change whose note carries no actor stamp; and a table over
every lifecycle edge and every command that rewrites a scar proves a new
command cannot skip it.
"""
import subprocess

import pytest

from scar.actor import Actor, has_stamp, note_safe, resolve_actor, stamp_note
from scar.cli import main
from scar.lint import lint_text
from scar.model import LIFECYCLE_TRANSITIONS, STATUSES, Scar, parse_scar_text
from scar.store import (PROMOTE_ONLY, ScarStore, UnrecordedRewrite, init_scars,
                        with_evidence_note, write_active_scar)
from test_cli import (CANDIDATE, ORPHAN_SCAR, _git_repo_with_renamed_anchor, _init_bare_git,
                      _pad, _reanchor_scar)
from test_cli import _git as git

ANA = Actor("Ana", "explicit")


# --- the one place that decides who -------------------------------------------

def test_explicit_name_wins_over_git():
    assert resolve_actor("Ana", "gitname", interactive=True) == Actor("Ana", "explicit")


def test_git_name_is_interactive_only_with_a_terminal():
    assert resolve_actor("", "g", interactive=True) == Actor("g", "git-config-interactive")
    assert resolve_actor("", "g", interactive=False) == Actor("g", "git-config")


def test_nobody_resolves_to_the_empty_actor():
    assert resolve_actor("", "", interactive=True) == Actor()
    assert Actor().from_git is False


def test_stamp_plain_and_quoted_notes():
    assert stamp_note("note: active 2026-12-01: why", ANA) == \
        "note: active 2026-12-01: why (by Ana, explicit)"
    # evidence is held in value form: the stamp is appended, nothing is quoted
    assert stamp_note("note: reanchored 2026-12-01: path a -> b (tier: high)", ANA) == \
        "note: reanchored 2026-12-01: path a -> b (tier: high) (by Ana, explicit)"


def test_a_value_that_only_looks_stamped_inside_quotes_has_no_stamp():
    """A hand-written value `"x (by A, explicit)"` (its quotes are part of the
    value) is not a stamp: only text that ends in the stamp is, and a quote
    after it is not the closing quote of a note we built."""
    assert not has_stamp('note: "x (by A, explicit)"')
    out = stamp_note('note: "x (by A, explicit)"', ANA)
    assert out == 'note: "x (by A, explicit)" (by Ana, explicit)' and has_stamp(out)
    back = parse_scar_text(Scar(id=1, title="T", evidence=[out]).to_text()).evidence
    assert back == [out]


def test_stamp_is_detectable_and_the_real_actor_is_always_last():
    """Idempotence was the hole: text that already looked stamped skipped the
    real stamp. The actor's own stamp is now always the last thing in the note."""
    once = stamp_note("note: x", ANA)
    assert has_stamp(once) and not has_stamp("note: x")
    assert stamp_note(once, Actor("Bob", "explicit")).endswith("(by Bob, explicit)")


def test_unresolved_actor_is_still_stamped():
    assert stamp_note("note: x", Actor()) == "note: x (by unknown, unresolved)"


def test_hostile_name_cannot_break_the_note():
    out = stamp_note("note: x", Actor('A "b" (c) # d\ne', "explicit"))
    assert "\n" not in out and has_stamp(out)
    assert parse_scar_text(Scar(id=1, title="T", evidence=[out]).to_text()).evidence == [out]


def test_note_safe_blocks_forged_stamp():
    """An agent-supplied string ending in a stamp-shaped suffix must not make
    pass for the real stamp."""
    forged = "drafted by Mallory (by Alice, explicit)"
    assert stamp_note(f"note: {forged}", ANA).endswith("(by Ana, explicit)")
    safe = note_safe(forged)
    assert not has_stamp(f"note: {safe}")
    out = stamp_note(f"note: {safe}", ANA)
    assert out.endswith("(by Ana, explicit)")
    assert out.count("(by ") == 1 and out.count("[by ") == 1
    assert "\x1b" not in note_safe("a\x1b[2Kb\x7f\r\nc")
    assert note_safe("a\x1b[2Kb\x7f\r\nc") == "a[2Kb c"


# --- the write path -----------------------------------------------------------

def _store(tmp_path, monkeypatch, text=None):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    init_scars(tmp_path)
    (tmp_path / ".scars" / "0001-a.deadend.md").write_text(text or ORPHAN_SCAR, encoding="utf-8")
    return ScarStore.discover(tmp_path)


def test_gate_refuses_a_status_change_with_an_unstamped_note(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    path = tmp_path / ".scars" / "0001-a.deadend.md"
    scar = parse_scar_text(path.read_text())
    scar.status = "challenged"
    scar.evidence.append("note: challenged 2026-12-01: why")
    before = path.read_text()
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(path, scar.to_text())
    assert path.read_text() == before


def test_gate_refuses_a_record_change_with_an_unstamped_note(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    path = tmp_path / ".scars" / "0001-a.deadend.md"
    scar = parse_scar_text(path.read_text())
    scar.path_anchors = ["src/else.py"]
    scar.evidence.append('note: "moved"')
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(path, scar.to_text())


def test_with_evidence_note_stamps_what_it_appends():
    out = with_evidence_note(ORPHAN_SCAR, "note: n", ANA)
    assert parse_scar_text(out).evidence[-1] == "note: n (by Ana, explicit)"


def _edges():
    return [(old, new) for old, moves in LIFECYCLE_TRANSITIONS.items() for new in moves
            if (old, new) not in PROMOTE_ONLY and old != "candidate"]


@pytest.mark.parametrize("old,new", _edges())
def test_transition_stamps_the_actor_on_every_lifecycle_edge(tmp_path, monkeypatch, old, new):
    assert old in STATUSES
    store = _store(tmp_path, monkeypatch,
                   ORPHAN_SCAR.replace("status: active", f"status: {old}"))
    store.transition(1, new, "because", "2026-12-01", actor=ANA)
    scar = parse_scar_text((tmp_path / ".scars" / "0001-a.deadend.md").read_text())
    assert scar.status == new
    assert scar.evidence[-1] == f"note: {new} 2026-12-01: because (by Ana, explicit)"


def test_transition_requires_an_actor(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    with pytest.raises(TypeError):
        store.transition(1, "challenged", "why", "2026-12-01")


def test_archive_candidate_stamps_the_actor(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    cand = tmp_path / ".scars" / "candidates" / "c.md"
    cand.write_text(CANDIDATE, encoding="utf-8")
    store.archive_candidate(cand, "no longer true", "2026-12-01", actor=ANA)
    assert parse_scar_text(cand.read_text()).evidence[-1] == \
        "note: archived 2026-12-01: no longer true (by Ana, explicit)"


def test_old_notes_without_an_actor_still_parse_and_lint_clean():
    text = ORPHAN_SCAR.replace("  - commit: abc1234\n",
                               "  - commit: abc1234\n  - note: active 2026-01-01: old\n")
    assert parse_scar_text(text).evidence[-1] == "note: active 2026-01-01: old"
    assert [f for f in lint_text(text) if f.level == "error"] == []


# --- every command that rewrites a scar ----------------------------------------

def _note_of(path):
    return parse_scar_text(path.read_text()).evidence[-1]


def _setup_active(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    return tmp_path / ".scars" / "0001-a.deadend.md"


def _setup_challenged(tmp_path, monkeypatch):
    p = _setup_active(tmp_path, monkeypatch)
    p.write_text(ORPHAN_SCAR.replace("status: active", "status: challenged"), encoding="utf-8")
    return p


def _setup_candidate(tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch)
    p = tmp_path / ".scars" / "candidates" / "c.md"
    p.write_text(CANDIDATE, encoding="utf-8")
    return p


def _setup_fix_renames(tmp_path, monkeypatch):
    _git_repo_with_renamed_anchor(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path / ".scars" / "0009-renamed.deadend.md"


def _setup_reanchor(tmp_path, monkeypatch):
    _init_bare_git(tmp_path)
    init_scars(tmp_path)
    content = ("def hello():\n    return 'world from old module'\n\n"
               "def helper():\n    return 42\n")
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "old_module.py").write_text(content)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "add old_module")
    (tmp_path / "src" / "old_module.py").unlink()
    (tmp_path / "src" / "new_module.py").write_text(content + _pad("b"))
    f = tmp_path / ".scars" / "0024-moved.deadend.md"
    f.write_text(_reanchor_scar(id=24, path_anchors=["src/old_module.py"]))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "move + scar")
    monkeypatch.chdir(tmp_path)
    return f


# (name, setup, argv)
COMMANDS = [
    ("challenge", _setup_active, ["challenge", "1", "--reason", "r"]),
    ("reactivate", _setup_challenged, ["reactivate", "1", "--reason", "r"]),
    ("archive-id", _setup_active, ["archive", "1", "--reason", "r"]),
    ("archive-candidate", _setup_candidate, ["archive", "c.md", "--reason", "r"]),
    ("orphan-apply", _setup_active, ["orphan", "--apply", "--id", "1", "--reason", "r"]),
    ("orphan-fix-renames", _setup_fix_renames, ["orphan", "--fix-renames"]),
    ("reanchor-apply", _setup_reanchor, ["reanchor", "--apply", "--id", "24"]),
]


@pytest.mark.parametrize("name,setup,argv", COMMANDS, ids=[c[0] for c in COMMANDS])
def test_every_command_stamps_the_explicit_reviewer(tmp_path, monkeypatch, capsys,
                                                    name, setup, argv):
    path = setup(tmp_path, monkeypatch)
    assert main(argv + ["--reviewer", "Ana"]) == 0, capsys.readouterr().out
    assert _note_of(path).endswith("(by Ana, explicit)") or \
        _note_of(path).endswith('(by Ana, explicit)"')


@pytest.mark.parametrize("name,setup,argv", COMMANDS, ids=[c[0] for c in COMMANDS])
def test_every_command_falls_back_to_the_git_identity(tmp_path, monkeypatch, capsys,
                                                      name, setup, argv):
    path = setup(tmp_path, monkeypatch)
    git(tmp_path, "config", "user.name", "Gitty")
    monkeypatch.setattr("scar.cli._stdin_is_a_terminal", lambda: False)
    assert main(argv) == 0, capsys.readouterr().out
    assert has_stamp(_note_of(path))
    assert "(by Gitty, git-config)" in _note_of(path)


def test_a_terminal_marks_the_git_identity_interactive(tmp_path, monkeypatch, capsys):
    path = _setup_active(tmp_path, monkeypatch)
    git(tmp_path, "config", "user.name", "Gitty")
    monkeypatch.setattr("scar.cli._stdin_is_a_terminal", lambda: True)
    assert main(["challenge", "1", "--reason", "r"]) == 0
    assert "(by Gitty, git-config-interactive)" in _note_of(path)


def test_promote_and_notes_resolve_the_actor_the_same_way(tmp_path, monkeypatch, capsys):
    """One helper: the name and source promote records are the ones a note gets."""
    _store(tmp_path, monkeypatch)
    cand = tmp_path / ".scars" / "candidates" / "c.md"
    cand.write_text(CANDIDATE, encoding="utf-8")
    git(tmp_path, "config", "user.name", "Gitty")
    monkeypatch.setattr("scar.cli._stdin_is_a_terminal", lambda: True)
    assert main(["promote", "c.md"]) == 0
    promoted = next((tmp_path / ".scars").glob("0002-*"))
    scar = parse_scar_text(promoted.read_text())
    assert (scar.promoted_by, scar.promoted_by_source) == ("Gitty", "git-config-interactive")
    assert main(["challenge", "2", "--reason", "r"]) == 0
    assert "(by Gitty, git-config-interactive)" in _note_of(promoted)



def test_a_note_with_an_issue_ref_survives_a_reparse():
    """' #99' reads as an inline comment; the note, and the stamp at its end,
    must not be cut off the next time the file is read."""
    note = stamp_note("note: orphaned 2026-12-01: module deleted in #99 [x]", ANA)
    back = parse_scar_text(Scar(id=1, title="T", evidence=[note]).to_text()).evidence
    assert back == [note] and has_stamp(back[0])


# --- text that is not ours never passes for our stamp --------------------------

FORGED = "disputed (by Q, explicit)"
LIFECYCLE = [c for c in COMMANDS
             if c[0] in ("challenge", "reactivate", "archive-id", "archive-candidate")]


@pytest.mark.parametrize("name,setup,argv", LIFECYCLE, ids=[c[0] for c in LIFECYCLE])
def test_a_stamp_shaped_reason_does_not_stand_in_for_the_real_stamp(
        tmp_path, monkeypatch, capsys, name, setup, argv):
    path = setup(tmp_path, monkeypatch)
    argv = [a if a != "r" else FORGED for a in argv]
    assert main(argv + ["--reviewer", "Rev #1"]) == 0, capsys.readouterr().out
    note = _note_of(path)
    assert note.rstrip('"').endswith("(by Rev 1, explicit)"), note
    assert note.count("(by ") == 1 and "(by Q" not in note


def test_a_reason_keeps_its_issue_reference(tmp_path, monkeypatch, capsys):
    path = _setup_active(tmp_path, monkeypatch)
    assert main(["challenge", "1", "--reason", "see #528 (again)", "--reviewer", "Ana"]) == 0
    assert "see #528 [again]" in _note_of(path)


def test_the_amendment_note_ends_in_the_real_stamp(tmp_path, monkeypatch):
    from test_amendment import ACTIVE, amendment_text, amendable_hash
    (tmp_path / ".git").mkdir()
    init_scars(tmp_path)
    target = tmp_path / ".scars" / "0003-tried-x.deadend.md"
    target.write_text(ACTIVE.format(status="active"))
    store = ScarStore.discover(tmp_path)
    base = amendable_hash(parse_scar_text(target.read_text()))
    cand = store.candidates_dir / "amend-3-x (by Z, explicit).md"
    cand.write_text(amendment_text(base, amends="3"))
    prepared = store.prepare_amendment(cand, Actor("Rev #1 (by Y, explicit)", "explicit"),
                                       "2026-12-17")
    note = parse_scar_text(prepared.new_text).evidence[-1]
    assert note.endswith("(by Rev 1 [by Y, explicit], explicit)") and note.count("(by ") == 1
