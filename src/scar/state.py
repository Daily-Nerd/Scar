"""The one owner of where Scar's machine state lives (#538).

Every module that needs a state path asks ``state_dir()``. Nothing else reads
``SCAR_STATE_DIR`` or types the directory name, and a structural test
(tests/test_state_dir.py) fails when one does.

Stdlib only and cheap: this is on the hook hot path. The home directory is read
from ``Path.home()`` at call time, one private ``_home()`` for the new and the
old location alike.

Phased move, nothing is copied or renamed: the bytes stay in the legacy folder
(``~/.claude/scar-state``) for every version, and ``~/.scar/state`` is a symlink
to it. An older CLI and a newer one (which writes to the real folder and shows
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
    HOME_BLOCKED = "home-blocked"      # ~/.scar is a file, or cannot be created
    NO_SYMLINK = "no-symlink"          # the platform or the account refuses symlinks
    OCCUPIED = "occupied"              # ~/.scar/state already exists as a real folder or file
    FOREIGN_LINK = "foreign-link"      # ~/.scar/state links somewhere else
    LEGACY_BLOCKED = "legacy-blocked"  # the legacy folder cannot be created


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


def _ensure_link(legacy: Path, link: Path) -> Resolution:
    try:
        legacy.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return Resolution(legacy, Status.LEGACY_BLOCKED, f"cannot create {legacy}: {exc}")
    try:
        link.parent.mkdir(exist_ok=True)
    except OSError as exc:
        return Resolution(legacy, Status.HOME_BLOCKED, f"cannot create {link.parent}: {exc}")
    try:
        os.lstat(link)
    except FileNotFoundError:
        return _make_link(legacy, link)
    except OSError as exc:
        return Resolution(legacy, Status.HOME_BLOCKED, f"cannot read {link}: {exc}")
    return _classify(legacy, link)


def _classify(legacy: Path, link: Path) -> Resolution:
    """What is at ``~/.scar/state`` when it is not the cheap exact match."""
    try:
        st = os.lstat(link)
    except OSError as exc:
        return Resolution(legacy, Status.HOME_BLOCKED, f"cannot read {link}: {exc}")
    if stat.S_ISLNK(st.st_mode):
        try:
            target = os.readlink(link)
        except OSError as exc:
            return Resolution(legacy, Status.FOREIGN_LINK, f"cannot read {link}: {exc}")
        if os.path.realpath(link) == os.path.realpath(legacy):
            return Resolution(link, Status.LINKED)
        return Resolution(legacy, Status.FOREIGN_LINK, f"{link} points to {target}")
    kind = "folder" if stat.S_ISDIR(st.st_mode) else "file"
    return Resolution(legacy, Status.OCCUPIED, f"{link} already exists as a real {kind}")


def _make_link(legacy: Path, link: Path) -> Resolution:
    """One ``symlink`` onto the final name: atomic, so ``~/.scar/state`` is never
    missing-then-partial, and it fails rather than overwrite anything that
    appeared since the check. Whatever won the race is classified, not replaced."""
    try:
        os.symlink(legacy, link, target_is_directory=True)
    except FileExistsError:
        return _classify(legacy, link)
    except (OSError, NotImplementedError) as exc:
        return Resolution(legacy, Status.NO_SYMLINK, f"cannot create a symlink: {exc}")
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


def describe(res: Resolution | None = None) -> list[str]:
    """Doctor lines: where state lives and why, whichever way it went (scar #20:
    a health line that only reports success is blind to the failures)."""
    res = res or resolve()
    if res.status is Status.LINKED:
        return [f"state: {res.path} -> {legacy_state_dir()} (linked)"]
    if res.status is Status.OVERRIDE:
        return [f"state: {res.path} (override)"]
    return [f"state: {res.path} (fallback: {res.status.value}, {res.detail})",
            f"state: {_STEPS[res.status]}"]


def notice(res: Resolution | None = None) -> str | None:
    """The one-time text for a fallback, or None. Printed by non-hook commands
    only, once per folder: an exclusive-create marker decides who prints, so two
    commands racing cannot both."""
    res = res or resolve()
    if res.status not in _NOTICE:
        return None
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
