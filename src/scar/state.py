"""The one owner of where Scar's machine state lives (#538).

Every module that needs a state path asks ``state_dir()``. Nothing else reads
``SCAR_STATE_DIR`` or types the directory name, and a structural test
(tests/test_state_dir.py) fails when one does.

Stdlib only and cheap: this is on the hook hot path. The home directory is read
from ``Path.home()`` at call time, one private ``_home()`` for the new and the
old location alike, so source and destination of a move can never disagree.
"""

from __future__ import annotations

import enum
import os
from dataclasses import dataclass
from pathlib import Path

OVERRIDE_ENV = "SCAR_STATE_DIR"


def _home() -> Path:
    return Path.home()


def scar_home() -> Path:
    """Scar's own folder, ``~/.scar``. Not created here."""
    return _home() / ".scar"


def legacy_state_dir() -> Path:
    """Where state lived before it had a home of its own."""
    return _home() / ".claude" / "scar-state"


class Status(enum.Enum):
    OVERRIDE = "override"
    LEGACY = "legacy"


@dataclass(frozen=True)
class Resolution:
    path: Path
    status: Status
    detail: str = ""


def resolve() -> Resolution:
    override = os.environ.get(OVERRIDE_ENV)
    if override:
        return Resolution(Path(override), Status.OVERRIDE)
    return Resolution(legacy_state_dir(), Status.LEGACY)


def state_dir() -> Path:
    return resolve().path
