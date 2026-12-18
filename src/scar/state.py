"""The one owner of where Scar's machine state lives (#538).

Every module that needs a state path asks ``state_dir()``. Nothing else reads
``SCAR_STATE_DIR`` or types the directory name, and a structural test
(tests/test_state_dir.py) fails when one does.

Stdlib only and cheap: this is on the hook hot path. The home directory is read
from ``Path.home()`` at call time, one private ``_home()`` for the new and the
old location alike.

Phased move, nothing is copied or renamed: when ``~/.claude`` exists the bytes
stay in the legacy folder (``~/.claude/scar-state``) for every version, and
``~/.scar/state`` is a symlink to it. When ``~/.claude`` does not exist,
``~/.scar/state`` is a real folder from day one, marked so later runs keep it,
and nothing under ``~/.claude`` is ever created here: resolving creates nothing
that belongs to a host. An older CLI and a newer one (which writes to the real folder and shows
the link as its name) therefore write the same files. TODO(#538): the physical move
happens once, in the release that drops support for older CLIs.
"""

from __future__ import annotations

import enum
import os
import stat
from dataclasses import dataclass
from pathlib import Path

OVERRIDE_ENV = "SCAR_STATE_DIR"
NOTICE_MARKER = "state-link-notice"
# What state_dir() returns when there is nowhere Scar may write: no ``mkdir`` or
# write under it can succeed, so every writer fails the way it already does for
# an unwritable folder (hooks fail open and stay silent), and no ``~/.claude``
# is ever created by Scar. Never a real path; nothing is created to hold it.
NO_STATE = Path(os.devnull) / "scar-no-state"
HOME_MARKER = ".scar-home"  # inside a real ~/.scar/state that Scar made itself


def _home() -> Path:
    return Path.home()


def scar_home() -> Path:
    """Scar's own folder, ``~/.scar``. Not created here."""
    return _home() / ".scar"


def legacy_state_dir() -> Path:
    """The folder that physically holds the state, for every version."""
    return _home() / ".claude" / "scar-state"


def link_path() -> Path:
    """The name Scar's code, doctor and docs use: ``~/.scar/state``."""
    return scar_home() / "state"


class Status(enum.Enum):
    OVERRIDE = "override"              # SCAR_STATE_DIR is set; nothing else is looked at
    LINKED = "linked"                  # ~/.scar/state -> the legacy folder
    OWN_HOME = "own-home"              # real ~/.scar/state Scar made (no ~/.claude existed)
    HOME_BLOCKED = "home-blocked"      # ~/.scar is a file, or cannot be created
    NO_SYMLINK = "no-symlink"          # the platform or the account refuses symlinks
    OCCUPIED = "occupied"              # ~/.scar/state already exists as a real folder or file
    FOREIGN_LINK = "foreign-link"      # ~/.scar/state links somewhere else
    LEGACY_BLOCKED = "legacy-blocked"  # the legacy path is in the way (a file, or unreadable)


@dataclass(frozen=True)
class Resolution:
    path: Path
    status: Status
    detail: str = ""


def resolve() -> Resolution:
    """Where state is written right now, making the ``~/.scar/state`` link when
    it is missing.

    The steady state is one ``lstat`` and one ``readlink`` and writes nothing.
    With ``SCAR_STATE_DIR`` set the filesystem is not touched at all. Anything
    that prevents the link returns the legacy folder itself, with the reason in
    ``detail`` for doctor: state is never split, nothing is moved or deleted,
    and nothing is printed or raised, so a hook can call this."""
    override = os.environ.get(OVERRIDE_ENV)
    if override:
        return Resolution(Path(override), Status.OVERRIDE)
    legacy = legacy_state_dir()
    link = link_path()
    try:
        if stat.S_ISLNK(os.lstat(link).st_mode) and os.readlink(link) == str(legacy):
            return Resolution(link, Status.LINKED)
    except OSError:
        pass  # missing, or unreadable: the slow path decides
    return _ensure_link(legacy, link)


def _fallback(legacy: Path, status: Status, detail: str) -> Resolution:
    """Any reason the link or the real folder could not be used. With a
    ``~/.claude`` present the legacy folder takes the state, as before. Without
    one, writing there would create ``~/.claude`` and make Scar look like an
    installed Claude Code, so nothing is written at all."""
    path = legacy if os.path.lexists(legacy.parent) else NO_STATE
    return Resolution(path, status, detail)


def _ensure_link(legacy: Path, link: Path) -> Resolution:
    """The slow path. Reads before it writes, and creates nothing that belongs
    to a host: ``~/.claude`` and the legacy folder are never made here (a link
    to a legacy folder that does not exist yet is fine, writers make it)."""
    try:
        st = os.lstat(link)
    except FileNotFoundError:
        return _create(legacy, link)
    except OSError as exc:
        return _fallback(legacy, Status.HOME_BLOCKED, f"cannot read {link}: {exc}")
    return _classify(legacy, link, st)


def _create(legacy: Path, link: Path) -> Resolution:
    """Nothing at ``~/.scar/state`` yet. With no ``~/.claude`` there is no older
    CLI to share files with, so Scar owns a real folder from day one."""
    if not os.path.lexists(legacy.parent):
        return _make_home(legacy, link)
    try:
        os.lstat(legacy)
    except FileNotFoundError:
        pass
    except OSError as exc:
        return _fallback(legacy, Status.LEGACY_BLOCKED, f"cannot read {legacy}: {exc}")
    else:
        if not os.path.isdir(legacy):
            return _fallback(legacy, Status.LEGACY_BLOCKED, f"{legacy} exists and is not a folder")
    made = not os.path.lexists(link.parent)
    try:
        link.parent.mkdir(exist_ok=True)
    except OSError as exc:
        return _fallback(legacy, Status.HOME_BLOCKED, f"cannot create {link.parent}: {exc}")
    res = _make_link(legacy, link)
    if made and res.status is not Status.LINKED:
        _rmdir_if_empty(link.parent)  # a failed attempt leaves no ~/.scar behind
    return res


def _rmdir_if_empty(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass  # not empty, or already gone: either way not ours to force


def _make_home(legacy: Path, link: Path) -> Resolution:
    """Build the real folder with its marker beside it, then one ``rename`` onto
    the final name: a concurrent run sees no folder or a complete one, never an
    unmarked one it would mistake for somebody else's."""
    import shutil
    import tempfile

    made = not os.path.lexists(link.parent)
    try:
        link.parent.mkdir(exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".state-", dir=link.parent))
    except OSError as exc:
        if made:
            _rmdir_if_empty(link.parent)
        return _fallback(legacy, Status.HOME_BLOCKED, f"cannot create {link.parent}: {exc}")
    try:
        (tmp / HOME_MARKER).write_text("scar-made state folder: no ~/.claude existed\n")
        os.rename(tmp, link)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)  # lost the race, or cannot write
        try:
            st = os.lstat(link)
        except OSError as exc:
            return _fallback(legacy, Status.HOME_BLOCKED, f"cannot create {link}: {exc}")
        return _classify(legacy, link, st)
    return Resolution(link, Status.OWN_HOME)


def _classify(legacy: Path, link: Path, st: os.stat_result) -> Resolution:
    """What is at ``~/.scar/state`` when it is not the cheap exact match."""
    if stat.S_ISLNK(st.st_mode):
        try:
            target = os.readlink(link)
        except OSError as exc:
            return _fallback(legacy, Status.FOREIGN_LINK, f"cannot read {link}: {exc}")
        if os.path.realpath(link) == os.path.realpath(legacy):
            return Resolution(link, Status.LINKED)
        return _fallback(legacy, Status.FOREIGN_LINK, f"{link} points to {target}")
    if stat.S_ISDIR(st.st_mode) and os.path.exists(link / HOME_MARKER):
        return Resolution(link, Status.OWN_HOME)
    kind = "folder" if stat.S_ISDIR(st.st_mode) else "file"
    return _fallback(legacy, Status.OCCUPIED, f"{link} already exists as a real {kind}")


def _make_link(legacy: Path, link: Path) -> Resolution:
    """One ``symlink`` onto the final name: atomic, so ``~/.scar/state`` is never
    missing-then-partial, and it fails rather than overwrite anything that
    appeared since the check. Whatever won the race is classified, not replaced."""
    try:
        os.symlink(legacy, link, target_is_directory=True)
    except FileExistsError:
        try:
            return _classify(legacy, link, os.lstat(link))
        except OSError as exc:
            return _fallback(legacy, Status.HOME_BLOCKED, f"cannot read {link}: {exc}")
    except PermissionError as exc:
        return _fallback(legacy, Status.HOME_BLOCKED, f"cannot create {link}: {exc}")
    except (OSError, NotImplementedError) as exc:
        return _fallback(legacy, Status.NO_SYMLINK, f"cannot create a symlink: {exc}")
    return Resolution(link, Status.LINKED)


def state_dir() -> Path:
    """The folder writers use. While ``~/.scar/state`` is linked that is the real
    folder behind it, not the link: ``~/.scar/state`` is the name doctor and the
    docs show, and a writer's ``mkdir(parents=True)`` through a dangling link
    would fail where the real path just recreates the folder."""
    res = resolve()
    return legacy_state_dir() if res.status is Status.LINKED else res.path


_STEPS = {
    Status.HOME_BLOCKED: (
        "Scar cannot create ~/.scar, so it writes to ~/.claude/scar-state directly "
        "and nothing is lost. Make ~/.scar a folder it can write to (remove it if it "
        "is a file), or set SCAR_STATE_DIR to a folder you choose."),
    Status.NO_SYMLINK: (
        "This machine cannot create symbolic links, so Scar writes to "
        "~/.claude/scar-state directly and nothing is lost. Allow symlinks (on "
        "Windows, turn on Developer Mode) or set SCAR_STATE_DIR to a folder you "
        "choose."),
    Status.OCCUPIED: (
        "~/.scar/state already exists as something other than a link, so Scar left "
        "it alone and writes to ~/.claude/scar-state. Move it aside if you want "
        "the link, or set SCAR_STATE_DIR to a folder you choose."),
    Status.FOREIGN_LINK: (
        "~/.scar/state is a link to somewhere else, so Scar never writes through it "
        "and uses ~/.claude/scar-state. Remove that link to let Scar make its own, "
        "or set SCAR_STATE_DIR to a folder you choose."),
    Status.LEGACY_BLOCKED: (
        "Scar cannot create ~/.claude/scar-state (is a file in the way?), so hooks "
        "cannot record anything. Fix that path, or set SCAR_STATE_DIR to a folder "
        "you choose."),
}

_NOTICE = set(_STEPS)

_FIX = {
    Status.HOME_BLOCKED: "make ~/.scar a folder Scar can write to (remove it if it is a file)",
    Status.NO_SYMLINK: "allow symlinks (on Windows, turn on Developer Mode)",
    Status.OCCUPIED: "move ~/.scar/state aside so Scar can make its own",
    Status.FOREIGN_LINK: "remove that link with `rm ~/.scar/state` (no trailing slash)",
    Status.LEGACY_BLOCKED: "fix ~/.claude/scar-state",
}


def _no_state_steps(res: Resolution) -> str:
    return ("no state is written: ~/.claude does not exist, so there is no folder "
            f"to fall back to, and Scar will not create one. To fix it, {_FIX[res.status]}, "
            "or set SCAR_STATE_DIR to a folder you choose.")


def _unusable(path: Path) -> str:
    """Why writers could not use ``path``, or "". Absent is fine: writers make it.
    Doctor only, never the hot path."""
    if not os.path.lexists(path):
        return ""
    if not os.path.isdir(path):
        return f"{path} is not a folder"
    if not os.access(path, os.W_OK | os.X_OK):
        return f"{path} is not writable"
    return ""


def _unusable_lines(why: str) -> list[str]:
    return [f"state: unusable: {why}",
            f"state: {_UNUSABLE_STEPS}"]


_UNUSABLE_STEPS = (
    "Hooks cannot record anything until that is fixed. Make it a folder you can "
    "write to (move a file out of the way, or fix its permissions), or set "
    "SCAR_STATE_DIR to a folder you choose.")


def describe(res: Resolution | None = None) -> list[str]:
    """Doctor lines: where state lives and why, whichever way it went (scar #20:
    a health line that only reports success is blind to the failures)."""
    res = res or resolve()
    if res.status is Status.LINKED:
        lines = [f"state: {res.path} -> {legacy_state_dir()} (linked)"]
        why = _unusable(legacy_state_dir())
        return lines + (_unusable_lines(why) if why else [])
    if res.status is Status.OWN_HOME:
        lines = [f"state: {res.path} (real folder, made by Scar: no ~/.claude existed)"]
        why = _unusable(res.path)
        lines += _unusable_lines(why) if why else []
        legacy = legacy_state_dir()
        try:
            stray = sorted(p.name for p in legacy.iterdir()) if legacy.is_dir() else []
        except OSError:
            stray = []
        if stray:
            lines.append(
                f"state: an older Scar CLI is writing to {legacy} ({len(stray)} entries). "
                f"Scar does not merge or move them; upgrade that CLI, or set "
                f"SCAR_STATE_DIR on both to share one folder.")
        return lines
    if res.status is Status.OVERRIDE:
        return [f"state: {res.path} (override)"]
    if res.path == NO_STATE:
        return [f"state: none (fallback: {res.status.value}, {res.detail})",
                f"state: {_no_state_steps(res)}"]
    return [f"state: {res.path} (fallback: {res.status.value}, {res.detail})",
            f"state: {_STEPS[res.status]}"]


def notice(res: Resolution | None = None) -> str | None:
    """The one-time text for a fallback, or None. Printed by non-hook commands
    only, once per folder: an exclusive-create marker decides who prints, so two
    commands racing cannot both."""
    res = res or resolve()
    if res.status not in _NOTICE:
        return None
    if res.path == NO_STATE:
        # Nowhere to put a marker, so it is said on every human command.
        return f"scar: {_no_state_steps(res)} ({res.detail})"
    try:
        # Resolving creates nothing; this is a human command recording that it
        # spoke, in the folder a writer would make on its first write anyway.
        res.path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # a file in the way: cannot record it, so say it again
    else:
        try:
            fd = os.open(res.path / NOTICE_MARKER, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return None
        except OSError:
            pass  # cannot record it: say it again rather than never
        else:
            os.close(fd)
    return (f"scar: state is written to {res.path}, not through ~/.scar/state "
            f"({res.status.value}).\n  {_STEPS[res.status]}")
