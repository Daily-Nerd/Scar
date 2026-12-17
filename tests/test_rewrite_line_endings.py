"""Every command that rewrites a scar file keeps that file's line endings (#464).

Each scenario is built twice, once LF and once CRLF, in separate repos, and the
same command runs on both. The CRLF result must be all CRLF, and must equal the
LF result once its endings are normalised, so the only difference a line-ending
bug can hide in is the endings themselves. A second check pins which lines the
command was allowed to remove.
"""
import json
import subprocess

import pytest

from scar.cli import main
from scar.store import init_scars

from test_cli import (MULTI_ANCHOR_ORPHAN, _git_repo_with_renamed_anchor, _init_bare_git,
                      _reanchor_scar)
from test_resign import ORG, STALE, scar_text
from test_resign import fakes as resign_fakes  # noqa: F401  (fixture)
from test_write_gate_cli import _moved_module_repo, sign


@pytest.fixture
def fakes(request):
    return request.getfixturevalue("resign_fakes")


def _configure(repo):
    (repo / ".scars" / "config.json").write_text(json.dumps({"org": ORG, "signed_from": 1}))


def _to_crlf(path):
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))


def _act_lines(path):
    return {line for line in path.read_text().splitlines() if line.startswith("promotion_")}


def _fix_renames(repo, signed):
    _git_repo_with_renamed_anchor(repo)
    p = repo / ".scars" / "0009-renamed.deadend.md"
    if signed:
        sign(p)
        _configure(repo)
    return p, ["orphan", "--fix-renames"], {"  - path: src/old_home.py"} | _act_lines(p)


def _reanchor(repo, signed):
    p = _moved_module_repo(repo, 24, signed=signed)
    if signed:
        _configure(repo)
    return p, ["reanchor", "--apply", "--id", "24"], {"  - path: src/old_module.py"} | _act_lines(p)


def _orphan_apply(repo, signed):
    _init_bare_git(repo)
    init_scars(repo)
    p = repo / ".scars" / "0005-both.deadend.md"
    p.write_text(MULTI_ANCHOR_ORPHAN)
    return p, ["orphan", "--apply", "--id", "5", "--reason", "gone"], {"status: active"}


def _lifecycle(status, argv):
    def build(repo, signed):
        _init_bare_git(repo)
        init_scars(repo)
        p = repo / ".scars" / "0001-x.deadend.md"
        p.write_text(_reanchor_scar(id=1, path_anchors=["src/"]))
        if signed:
            sign(p)
            _configure(repo)
        p.write_text(p.read_text().replace("status: active", f"status: {status}"))
        return p, argv, {f"status: {status}"}
    return build


def _resign(repo, signed):
    _init_bare_git(repo)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "root"],
                   check=True)
    init_scars(repo)
    _configure(repo)
    p = repo / ".scars" / "0001-x.deadend.md"
    p.write_bytes(scar_text(act=STALE).encode())
    return p, ["resign", "--id", "1"], set(STALE.splitlines())


APPLIED = {
    "fix-renames unsigned": (_fix_renames, False),
    "fix-renames signed": (_fix_renames, True),
    "reanchor unsigned": (_reanchor, False),
    "reanchor signed": (_reanchor, True),
    "orphan --apply": (_orphan_apply, False),
    "challenge unsigned": (_lifecycle("active", ["challenge", "1", "--reason", "r"]), False),
    "challenge signed": (_lifecycle("active", ["challenge", "1", "--reason", "r"]), True),
    "archive unsigned": (_lifecycle("active", ["archive", "1", "--reason", "r"]), False),
    "archive signed": (_lifecycle("active", ["archive", "1", "--reason", "r"]), True),
    "reactivate unsigned": (_lifecycle("challenged", ["reactivate", "1", "--reason", "r"]), False),
    "reactivate signed": (_lifecycle("challenged", ["reactivate", "1", "--reason", "r"]), True),
    "resign": (_resign, True),
}


def _run(tmp_path, monkeypatch, name, crlf, capsys):
    builder, signed = APPLIED[name]
    repo = tmp_path / ("crlf" if crlf else "lf")
    repo.mkdir()
    monkeypatch.chdir(repo)
    p, argv, may_vanish = builder(repo, signed)
    if crlf:
        _to_crlf(p)
    before = p.read_bytes().decode()
    capsys.readouterr()
    assert main(argv) == 0, capsys.readouterr().out
    return before, p.read_bytes().decode(), may_vanish


@pytest.mark.parametrize("name", list(APPLIED))
def test_a_rewrite_keeps_the_files_line_endings(tmp_path, monkeypatch, capsys, fakes, name):
    lf_before, lf_after, may_vanish = _run(tmp_path, monkeypatch, name, False, capsys)
    _, crlf_after, _ = _run(tmp_path, monkeypatch, name, True, capsys)

    assert "\r" not in lf_after
    assert "\r\n" in crlf_after and "\n" not in crlf_after.replace("\r\n", "")
    assert crlf_after.replace("\r\n", "\n") == lf_after

    kept = set(lf_after.splitlines())
    gone = {line for line in lf_before.splitlines() if line not in kept}
    assert gone <= may_vanish, f"unexpected lines changed: {gone - may_vanish}"
    assert gone, "the command changed nothing"


def _plain(repo):
    init_scars(repo)
    p = repo / ".scars" / "0001-x.deadend.md"
    p.write_text(_reanchor_scar(id=1, path_anchors=["src/"]))
    return p


def test_write_active_scar_does_not_guess_for_a_mixed_file(tmp_path):
    from scar.store import write_active_scar
    p = _plain(tmp_path)
    p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n", 3))
    write_active_scar(p, p.read_text().replace("confidence: 0.8", "confidence: 0.9"))
    assert b"\r" not in p.read_bytes()


def test_write_active_scar_writes_text_that_carries_its_own_crs_as_given(tmp_path):
    from scar.store import write_active_scar
    p = _plain(tmp_path)
    _to_crlf(p)
    mixed = p.read_bytes().decode().replace("confidence: 0.8\r\n", "confidence: 0.9\n")
    write_active_scar(p, mixed)
    assert p.read_bytes().decode() == mixed


# -- a lone CR in a CRLF file (#528 review, round 3) -------------------------
# The signed path reads the file untranslated, so a lone CR stayed inside a
# value and the writer refused it with a traceback. The reader (and lint) turn
# it into a line end; the one translation now serves both.

def _lone_cr(path):
    raw = path.read_bytes()
    assert b"created: 2026-06-10" in raw  # outside the signed record
    path.write_bytes(raw.replace(b"created: 2026-06-10", b"created: 2026-06-10\rX", 1))


def test_with_evidence_note_reads_text_as_the_file_layer_does():
    from scar.actor import Actor
    from scar.model import parse_scar_text
    from scar.store import with_evidence_note
    text = ("---\r\nid: 1\r\ntype: fence\r\ntitle: A\r\ncreated: 2026-01-01\rB\r\nseverity: medium\r\n"
            "status: active\r\n---\r\n\r\nbody\r\n")
    out = with_evidence_note(text, "note: moved", Actor("t", "explicit"))
    assert "\n" not in out.replace("\r\n", "")
    scar = parse_scar_text(out.replace("\r\n", "\n"))
    assert scar.created == "2026-01-01" and scar.evidence[-1].startswith("note: moved")


def test_signed_fix_renames_reads_a_lone_cr_like_the_unsigned_path(tmp_path, monkeypatch, capsys, fakes):
    repo = tmp_path / "r"
    repo.mkdir()
    monkeypatch.chdir(repo)
    p, argv, _ = _fix_renames(repo, True)
    _to_crlf(p)
    _lone_cr(p)
    capsys.readouterr()
    assert main(argv) == 0, capsys.readouterr().out
    out = p.read_bytes().decode()
    assert "src/old_home.py" not in out.split("evidence:")[0]
