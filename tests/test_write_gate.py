"""One write gate for active scar files (#412)."""
import ast
from scar.actor import Actor
import base64
import json
import shutil
import stat
from pathlib import Path

import pytest

from scar import renames
from scar.model import parse_scar_text
from scar.record import record_hash
from scar.store import (ScarStore, SignedRecordWouldChange, UnrecordedRewrite, init_scars,
                        with_evidence_note, write_active_scar)

REAL_SCARS = Path(__file__).resolve().parent.parent / ".scars"


def _real_active():
    store = ScarStore(REAL_SCARS.parent, REAL_SCARS)
    return [(f.name, s.id) for f, s in store.active()]


def _copy_repo(tmp_path):
    root = tmp_path / "copy"
    shutil.copytree(REAL_SCARS, root / ".scars", ignore=shutil.ignore_patterns("candidates"))
    return root


def test_real_scar_set_is_not_empty():
    assert len(_real_active()) >= 20


@pytest.mark.parametrize("name,scar_id", _real_active())
def test_transition_and_note_leave_the_record_of_every_real_scar_unchanged(
        tmp_path, name, scar_id):
    """Pin: the parse and reserialize round trip keeps the signed bytes."""
    root = _copy_repo(tmp_path)
    path = root / ".scars" / name
    before = record_hash(parse_scar_text(path.read_text(encoding="utf-8")))
    store = ScarStore(root, root / ".scars")
    store.append_evidence_note(scar_id, "note: pinned 2026-11-20: check", Actor("t", "explicit"))
    assert record_hash(parse_scar_text(path.read_text(encoding="utf-8"))) == before
    store.transition(scar_id, "challenged", "pin", "2026-11-20", actor=Actor("t", "explicit"))
    assert record_hash(parse_scar_text(path.read_text(encoding="utf-8"))) == before


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


def make_act(inputs_hash):
    payload = base64.urlsafe_b64encode(
        json.dumps({"inputs_hash": inputs_hash}).encode()).rstrip(b"=").decode()
    return f"h.{payload}.s"


@pytest.fixture
def repo(tmp_path):
    init_scars(tmp_path)
    return tmp_path


def write_scar(repo, n=1, *, act="matching", anchor="src/x.py", symbol=None):
    """act: None (unsigned), 'matching', 'stale' (hash of another record), or
    a raw string (used as the act text, e.g. a malformed one)."""
    lines = [f"id: {n}", "type: fence", f"title: Scar {n}", "severity: low",
             "confidence: 0.5", "created: 2026-11-01", 'authors: ["claude-code"]',
             "promoted_by: kibukx"]
    tail = ["anchors:", f"  - path: {anchor}"]
    if symbol:
        tail.append(f"  - symbol: {symbol}")
    tail.append("status: active")
    p = repo / ".scars" / f"{n:04d}-s{n}.fence.md"

    def write(extra):
        p.write_text("---\n" + "\n".join(lines + extra + tail) + "\n---\n\nBody.\n")

    write([])
    if act is not None:
        if act == "matching":
            act_text = make_act(record_hash(parse_scar_text(p.read_text())))
        elif act == "stale":
            act_text = make_act("uNOTTHISRECORD")
        else:
            act_text = act
        write([f"promotion_act: {act_text}"])
    return p


_REWRITE = [("path", "src/x.py", "src/y.py", 'note: "moved 2026-11-20: src/x.py -> src/y.py"')]


def test_signed_scar_anchor_rewrite_is_refused_and_leaves_bytes_alone(repo):
    p = write_scar(repo, 7)
    before = p.read_bytes()
    with pytest.raises(SignedRecordWouldChange) as exc:
        renames.apply_anchor_rewrites(p, _REWRITE, Actor("t", "explicit"))
    assert exc.value.scar_id == 7
    assert "scar 7" in str(exc.value) and "signed" in str(exc.value)
    assert p.read_bytes() == before


def test_unsigned_scar_anchor_rewrite_is_written(repo):
    p = write_scar(repo, 1, act=None)
    assert renames.apply_anchor_rewrites(p, _REWRITE, Actor("t", "explicit")) is True
    assert "- path: src/y.py" in p.read_text()


# ---------------------------------------------------------------------------
# #311: a rewrite of a scar's record or status leaves an evidence note
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("act", [None, "stale"])
def test_an_anchor_change_with_no_new_evidence_note_is_refused(repo, act):
    p = write_scar(repo, 5, act=act)
    before = p.read_bytes()
    with pytest.raises(UnrecordedRewrite) as exc:
        write_active_scar(p, _moved_anchor_text(p))
    assert exc.value.scar_id == 5
    assert "scar 5" in str(exc.value) and "evidence" in str(exc.value)
    assert p.read_bytes() == before


def test_a_status_change_with_no_new_evidence_note_is_refused(repo):
    p = write_scar(repo, 5, act=None)
    before = p.read_bytes()
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(p, p.read_text().replace("status: active", "status: challenged"))
    assert p.read_bytes() == before


def test_an_anchor_change_that_appends_a_note_is_written(repo):
    p = write_scar(repo, 5, act=None)
    new_text = with_evidence_note(_moved_anchor_text(p), 'note: "moved 2026-11-20"', Actor("t", "explicit"))
    write_active_scar(p, new_text)
    assert p.read_text() == new_text


def test_an_anchor_change_that_swaps_a_note_instead_of_adding_one_is_refused(repo):
    p = write_scar(repo, 5, act=None)
    ScarStore(repo, repo / ".scars").append_evidence_note(5, "note: first", Actor("t", "explicit"))
    before = p.read_bytes()
    swapped = _moved_anchor_text(p).replace("note: first", "note: second")
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(p, swapped)
    assert p.read_bytes() == before


def test_an_anchor_change_that_adds_a_note_but_drops_an_old_one_is_refused(repo):
    p = write_scar(repo, 5, act=None)
    store = ScarStore(repo, repo / ".scars")
    store.append_evidence_note(5, "note: first", Actor("t", "explicit"))
    store.append_evidence_note(5, "note: second", Actor("t", "explicit"))
    before = p.read_bytes()
    dropped = _moved_anchor_text(p).replace("note: first", "note: third")
    dropped = with_evidence_note(dropped.replace("  - note: second\n", ""), "note: fourth", Actor("t", "explicit"))
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(p, dropped)
    assert p.read_bytes() == before


def test_with_evidence_note_keeps_a_crlf_file_all_crlf(repo):
    p = write_scar(repo, 5, act=None)
    crlf = p.read_text().replace("\n", "\r\n")
    out = with_evidence_note(crlf, "note: n", Actor("t", "explicit"))
    assert "\n" not in out.replace("\r\n", "")
    assert parse_scar_text(out).evidence == ["note: n (by t, explicit)"]


def test_a_rewrite_outside_record_and_status_needs_no_note(repo):
    p = write_scar(repo, 5, act=None)
    write_active_scar(p, p.read_text().replace("confidence: 0.5", "confidence: 0.9"))
    assert "confidence: 0.9" in p.read_text()


def test_signed_scar_transition_and_note_are_written_and_act_still_matches(repo):
    p = write_scar(repo, 1)
    store = ScarStore(repo, repo / ".scars")
    store.append_evidence_note(1, "note: a", Actor("t", "explicit"))
    store.transition(1, "challenged", "why", "2026-11-20", actor=Actor("t", "explicit"))
    scar = parse_scar_text(p.read_text())
    assert scar.status == "challenged"
    assert scar.promotion_act
    from scar import presence
    assert presence.act_inputs_hash(scar.promotion_act) == record_hash(scar)


@pytest.mark.parametrize("act", ["stale", "not-a-jws"])
def test_already_stale_or_malformed_act_scar_stays_archivable(repo, act):
    p = write_scar(repo, 1, act=act)
    ScarStore(repo, repo / ".scars").transition(1, "archived", "done", "2026-11-20", actor=Actor("t", "explicit"))
    assert parse_scar_text(p.read_text()).status == "archived"


@pytest.mark.parametrize("act", ["stale", "not-a-jws"])
def test_already_stale_or_malformed_act_scar_anchor_rewrite_still_writes(repo, act):
    p = write_scar(repo, 1, act=act)
    assert renames.apply_anchor_rewrites(p, _REWRITE, Actor("t", "explicit")) is True


def test_dropping_the_act_line_while_the_record_is_unchanged_is_refused(repo):
    p = write_scar(repo, 3)
    before = p.read_bytes()
    new_text = "\n".join(
        line for line in p.read_text().split("\n") if not line.startswith("promotion_act:"))
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, new_text)
    assert p.read_bytes() == before


def test_altering_the_act_line_while_the_record_is_unchanged_is_refused(repo):
    p = write_scar(repo, 3)
    before = p.read_bytes()
    old_act = parse_scar_text(p.read_text()).promotion_act
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, p.read_text().replace(old_act, make_act("uOTHER")))
    assert p.read_bytes() == before


def _moved_anchor_text(p, anchor="src/y.py"):
    return p.read_text().replace("path: src/x.py", f"path: {anchor}")


def _act_for(text):
    return make_act(record_hash(parse_scar_text(text)))


def _with_act_line(text, act):
    old_act = parse_scar_text(text).promotion_act
    return text.replace(old_act, act)


def test_changed_record_with_a_new_act_made_for_it_is_written(repo):
    p = write_scar(repo, 4)
    moved = with_evidence_note(_moved_anchor_text(p), 'note: "moved 2026-11-20"', Actor("t", "explicit"))
    new_text = _with_act_line(moved, _act_for(moved))
    write_active_scar(p, new_text)
    assert p.read_text() == new_text
    from scar.record import act_matches_record
    assert act_matches_record(parse_scar_text(p.read_text())) is True


def test_changed_record_with_a_new_act_made_for_the_old_record_is_refused(repo):
    p = write_scar(repo, 4)
    before = p.read_bytes()
    moved = _moved_anchor_text(p)
    # hashes the OLD record, but is a different act text than the old one
    for_old_record = _act_for(p.read_text()).replace(".s", ".other")
    new_text = _with_act_line(moved, for_old_record)
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, new_text)
    assert p.read_bytes() == before


def test_changed_record_with_the_old_act_kept_is_refused(repo):
    p = write_scar(repo, 4)
    before = p.read_bytes()
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, _moved_anchor_text(p))
    assert p.read_bytes() == before


def test_changed_record_with_the_act_line_dropped_is_refused(repo):
    p = write_scar(repo, 4)
    before = p.read_bytes()
    dropped = "\n".join(line for line in _moved_anchor_text(p).split("\n")
                        if not line.startswith("promotion_act:"))
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, dropped)
    assert p.read_bytes() == before


def test_unchanged_record_with_a_different_matching_act_is_refused(repo):
    p = write_scar(repo, 4)
    before = p.read_bytes()
    # same record, act text differs (other signature part) and still matches it
    other = _act_for(p.read_text()).replace(".s", ".other")
    new_text = _with_act_line(p.read_text(), other)
    assert new_text != p.read_text()
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, new_text)
    assert p.read_bytes() == before


def test_changed_record_that_no_longer_parses_is_refused(repo):
    p = write_scar(repo, 4)
    before = p.read_bytes()
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, "---\nbroken: [\n---\n")
    assert p.read_bytes() == before


def test_unparseable_new_text_over_a_matching_act_is_refused(repo):
    p = write_scar(repo, 3)
    before = p.read_bytes()
    with pytest.raises(SignedRecordWouldChange):
        write_active_scar(p, "not a scar at all")
    assert p.read_bytes() == before


def test_a_write_that_keeps_act_and_record_goes_through(repo):
    p = write_scar(repo, 3)
    write_active_scar(p, p.read_text().replace("confidence: 0.5", "confidence: 0.9"))
    assert "confidence: 0.9" in p.read_text()


def test_the_write_is_atomic_and_keeps_the_file_mode(repo):
    p = write_scar(repo, 1, act=None)
    p.chmod(0o640)
    write_active_scar(p, p.read_text().replace("confidence: 0.5", "confidence: 0.9"))
    assert stat.S_IMODE(p.stat().st_mode) == 0o640
    assert [f.name for f in p.parent.iterdir() if f.name.startswith(".")] == []


def test_an_unparseable_file_on_disk_is_overwritten_with_the_new_text(repo):
    p = write_scar(repo, 1)
    new_text = write_scar(repo, 2, act=None).read_text()
    p.write_text("not a scar, no frontmatter at all\n")
    before = sorted(f.name for f in p.parent.iterdir())
    write_active_scar(p, new_text)
    assert p.read_text() == new_text
    assert sorted(f.name for f in p.parent.iterdir()) == before


@pytest.mark.parametrize("failing", ["os.replace", "shutil.copymode"])
def test_a_failed_write_raises_as_is_and_leaves_file_and_directory_alone(
        repo, monkeypatch, failing):
    p = write_scar(repo, 1, act=None)
    original = p.read_bytes()
    before = sorted(f.name for f in p.parent.iterdir())
    boom = OSError("disk says no")

    def fail(*args, **kwargs):
        raise boom

    monkeypatch.setattr(f"scar.atomic.{failing}", fail)
    with pytest.raises(OSError) as excinfo:
        write_active_scar(p, original.decode().replace("confidence: 0.5", "confidence: 0.9"))
    assert excinfo.value is boom
    assert p.read_bytes() == original
    assert sorted(f.name for f in p.parent.iterdir()) == before


def test_a_symlinked_scar_file_stays_a_symlink(repo, tmp_path_factory):
    target = tmp_path_factory.mktemp("elsewhere") / "real.md"
    p = write_scar(repo, 1, act=None)
    target.write_bytes(p.read_bytes())
    p.unlink()
    p.symlink_to(target)
    write_active_scar(p, target.read_text().replace("confidence: 0.5", "confidence: 0.9"))
    assert p.is_symlink() and "confidence: 0.9" in target.read_text()


# ---------------------------------------------------------------------------
# Guard: no fourth direct writer
# ---------------------------------------------------------------------------
SRC = Path(__file__).resolve().parent.parent / "src" / "scar"

# Every file-writing call site under src/scar, counted per module. Each entry
# is a write to something other than an active scar file, or the gate itself:
#   atomic.py    THE atomic replace (fdopen + os.replace), owned once (#430); the
#                gate, gc, cascade and the hook failure size cap all call it
#   store.py     init README/keep, candidate write, the exclusive create in
#                commit_promotion (the signing path), the amendment candidate's
#                exclusive create (#528, under candidates/ only); the gate's own
#                write is now a call to atomic.py, so 6 -> 4, then 5
#   cli.py       init example seed, a log append, candidate write
#   mcp.py       candidate write (scar_draft)
#   gc / cascade absent: their atomic replace moved to atomic.py (2 -> 0 each)
#   draftcheck.py the throttle and last-check marker touches, under state
#   hooks.py     log appends, and the hook failure record's append (#420); its
#                size-cap rewrite moved to atomic.py, so 6 -> 4; the drafter
#                marker touch, unseen until #538 taught the census touch(): 5.
#                The firing-log and violation-log appends moved to
#                firing_log.append_record (#536), so 5 -> 3
#   firing_log.py THE one append for the firing log and the candidate-activity
#                log (append_record, #536); the firing log's two writers and
#                append_candidate_activity all call it
#   installer.py hook and settings files
#   output.py    os.devnull, opened to replace a stdout whose reader left
#                (#551); no file on disk is written
#   state.py     ~/.scar/state itself (#538): the link (os.symlink), the
#                scar-made folder's marker and its rename onto the final name,
#                and the one-time notice marker's exclusive create (os.open)
# renames.py is absent on purpose: it writes only through the gate. If this
# test fails, the new write either targets an active scar file, in which case
# it must go through store.write_active_scar, or it targets something else and
# the table below gets one more line saying what.
ALLOWED_WRITE_SITES = {
    "atomic.py": 2,
    "cli.py": 3,
    "draftcheck.py": 2,
    "firing_log.py": 1,
    "hooks.py": 3,
    "installer.py": 8,
    "mcp.py": 1,
    "output.py": 1,
    "state.py": 4,
    "store.py": 5,
}

_WRITE_ATTRS = {"write_text", "write_bytes", "touch", "symlink_to", "hardlink_to"}
_WRITE_FUNCS = {("os", "replace"), ("os", "rename"), ("shutil", "copyfile"),
                ("shutil", "copy"), ("shutil", "copy2"), ("shutil", "move"),
                ("os", "symlink"), ("os", "link")}
_WRITE_FLAGS = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC"}


def _flags_write(call):
    """os.open(path, flags): a write when any write flag appears in flags."""
    flags = call.args[1] if len(call.args) >= 2 else next(
        (kw.value for kw in call.keywords if kw.arg == "flags"), None)
    return flags is not None and any(
        isinstance(n, ast.Attribute) and n.attr in _WRITE_FLAGS for n in ast.walk(flags))


def _mode_writes(call):
    mode = None
    if len(call.args) >= 2 and isinstance(call.args[1], ast.Constant):
        mode = call.args[1].value
    for kw in call.keywords:
        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
            mode = kw.value.value
    return isinstance(mode, str) and any(c in mode for c in "wax+")


def _count_writes(source):
    count = 0
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if isinstance(fn, ast.Attribute):
            owner = fn.value.id if isinstance(fn.value, ast.Name) else None
            if fn.attr in _WRITE_ATTRS or (owner, fn.attr) in _WRITE_FUNCS:
                count += 1
            elif (owner, fn.attr) == ("os", "open"):
                count += _flags_write(node)
            elif fn.attr in ("open", "fdopen") and _mode_writes(
                    node if owner in ("os",) else _shift(node)):
                count += 1
        elif isinstance(fn, ast.Name) and fn.id == "open" and _mode_writes(node):
            count += 1
    return count


def _write_sites():
    sites = {}
    for path in sorted(SRC.glob("*.py")):
        count = _count_writes(path.read_text(encoding="utf-8"))
        if count:
            sites[path.name] = count
    return sites


def _shift(call):
    """Path.open(mode) takes the mode first; present it like open(path, mode)."""
    shifted = ast.Call(func=call.func, args=[ast.Constant(None), *call.args],
                       keywords=call.keywords)
    return shifted


@pytest.mark.parametrize("source", [
    "os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)",
    "os.open(p, os.O_RDWR)",
    "os.open(p, flags=os.O_APPEND | os.O_WRONLY)",
    "os.symlink(a, b)",
    "p.symlink_to(a)",
    "os.link(a, b)",
    "p.hardlink_to(a)",
    "p.touch()",
    "marker(d).touch()",
])
def test_the_census_sees_every_way_to_create_or_write_a_file(source):
    """#538: os.open with write flags, links and touch() all put bytes or a
    name on disk; a census blind to them lets a new writer in unseen."""
    assert _count_writes(source) == 1


@pytest.mark.parametrize("source", [
    "os.open(p, os.O_RDONLY)",
    "os.open(p, os.O_RDONLY | os.O_NOFOLLOW)",
    "open(p)",
    "p.open()",
])
def test_the_census_does_not_count_a_read(source):
    assert _count_writes(source) == 0


def test_no_module_writes_a_file_outside_the_known_sites():
    assert _write_sites() == ALLOWED_WRITE_SITES


def test_renames_has_no_write_of_its_own():
    assert "renames.py" not in _write_sites()


def test_check_active_rewrite_matches_write_active_scar(tmp_path):
    """#528: the pre-write check raises exactly what the write raises, and
    writes nothing."""
    from scar.store import UnrecordedRewrite, check_active_rewrite, write_active_scar
    text = ("---\nid: 1\ntype: deadend\ntitle: T\nseverity: low\nconfidence: 0.5\n"
            "created: 2026-06-10\nauthors: [a]\nanchors:\n  - path: src/\n"
            "evidence:\n  - commit: abc1234\nstatus: active\n---\n\nBody.\n")
    path = tmp_path / "0001-t.deadend.md"
    path.write_text(text)
    changed = text.replace("status: active", "status: challenged")  # status moves, no note
    with pytest.raises(UnrecordedRewrite):
        check_active_rewrite(path, changed)
    with pytest.raises(UnrecordedRewrite):
        write_active_scar(path, changed)
    assert path.read_text() == text
    ok = changed.replace("  - commit: abc1234\n",
                         "  - commit: abc1234\n  - note: challenged 2026-07-01: x (by a, explicit)\n")
    check_active_rewrite(path, ok)  # no raise, no write
    assert path.read_text() == text
    write_active_scar(path, ok)
    assert path.read_text() == ok
