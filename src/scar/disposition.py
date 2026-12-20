"""One pure decision per match: show it, demote it, block, surface, or hold out.

Five places used to decide this by hand (Claude edit, Claude command, Codex,
Windsurf, `scar inject`) and each copied the path-only and cooldown rules. This
module owns the rule. A caller supplies what is host specific, the
`already_shown` predicate, and renders and logs from what comes back.

Pure: no I/O, no clock, no config. `already_shown` and `arm_of` are callables
the caller passes. Stdlib plus `match` only, so the hook hot path stays light.

Apply the experiment after ranking and capping. Hiding a slot never promotes
a lower-ranked match. Pull requests for information always bypass assignment.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable

from .match import ScarMatch, has_content_signal

# Channels. Codex apply_patch uses `edit` (it is an edit with a per-target
# predicate); Codex Bash uses `command`.
EDIT = "edit"
COMMAND = "command"
WINDSURF = "windsurf"
PULL = "pull"
CHANNELS = frozenset({EDIT, COMMAND, WINDSURF, PULL})

# Outcomes.
FULL = "full"
DEMOTED = "demoted"
BLOCK = "block"
SURFACE_ONLY = "surface_only"
HELD_OUT = "held_out"


def assign_arm(experiment_id: str, session_key: str, scar_id: int, share: float) -> str:
    """v1: one reproducible draw per experiment, session and scar.

    Use the logged session key. Retries and multiple adapters for a call
    must agree, even if the host changes its per-call id.
    """
    digest = hashlib.sha256(b"scar-holdout-v1\0" + experiment_id.encode() + b"\0"
                            + session_key.encode() + b"\0" + str(scar_id).encode()).digest()
    return HELD_OUT if int.from_bytes(digest[:8], "big") < int(share * 2**64) else "treated"


# Why a one-liner was demoted (#284). `demoted_ids` alone flattens two
# opposite facts: a path-only match proved the FILE was in scope and nothing
# about the edit matched (weak), while a cooldown demotion matched the edit
# CONTENT and was suppressed only to avoid repeating itself (strong). The CODE
# reaches the log keyed by scar id; the PROSE reaches the agent.
DEMOTED_PATH_ONLY = "path-only"
DEMOTED_COOLDOWN = "cooldown"
DEMOTION_PROSE = {
    DEMOTED_PATH_ONLY: "path-only match",
    DEMOTED_COOLDOWN: "already shown in the last 4h",
}


@dataclass(frozen=True)
class Assignment:
    experiment: str
    arm: str
    share: float
    assign: str
    prereg_sha256: str

    def as_row(self, armed: bool) -> dict:
        return {"experiment": self.experiment, "arm": self.arm, "share": self.share,
                "assign": self.assign, "prereg_sha256": self.prereg_sha256, "armed": armed}


@dataclass(frozen=True)
class Disposition:
    match: ScarMatch
    kind: str
    reason: str | None  # a DEMOTED_* code when kind is `demoted`, else None
    assignment: Assignment | None

    @property
    def arm(self) -> str | None:
        return self.assignment.arm if self.assignment else None


@dataclass(frozen=True)
class RenderInputs:
    full: list            # scars rendered with their body
    demoted: list         # (scar, prose) pairs rendered as one line
    block: list           # scars a blocking host bounces the action for
    visible_total: int | None  # the header's "of M", never counting held-out


def _never(match: ScarMatch) -> bool:
    return False


def dispose(matches: list[ScarMatch], channel: str, *,
            already_shown: Callable[[ScarMatch], bool] = _never,
            arm_of: Callable[[ScarMatch], Assignment | None] | None = None) -> list[Disposition]:
    """One Disposition per match, in input order.

    edit: no content signal -> demoted(path-only); shown recently -> demoted
    (cooldown); else full. command: shown recently -> demoted(cooldown); else
    full (a command anchor has no path-only case). windsurf: content signal and
    not fired yet -> block; everything else surface_only (never demoted, the
    model does not see it). pull: no content signal -> demoted(path-only); else
    full; `already_shown` is not consulted, a pull has no cooldown."""
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel {channel!r}")
    if channel == PULL and arm_of is not None:
        raise ValueError("a pull channel is never controlled")
    out: list[Disposition] = []
    for match in matches:
        base = _one(match, channel, already_shown)
        assignment = arm_of(match) if arm_of is not None and base.kind != SURFACE_ONLY else None
        if assignment is None:
            out.append(base)
        elif assignment.arm == HELD_OUT:
            out.append(Disposition(match, HELD_OUT, None, assignment))
        else:
            out.append(Disposition(match, base.kind, base.reason, assignment))
    return out


def _one(match: ScarMatch, channel: str,
         already_shown: Callable[[ScarMatch], bool]) -> Disposition:
    if channel == WINDSURF:
        if has_content_signal(match) and not already_shown(match):
            return Disposition(match, BLOCK, None, None)
        return Disposition(match, SURFACE_ONLY, None, None)
    if channel in (EDIT, PULL) and not has_content_signal(match):
        return Disposition(match, DEMOTED, DEMOTED_PATH_ONLY, None)
    if channel != PULL and already_shown(match):
        return Disposition(match, DEMOTED, DEMOTED_COOLDOWN, None)
    return Disposition(match, FULL, None, None)


def render_inputs(dispositions: list[Disposition],
                  census_total: int | None) -> RenderInputs:
    """What a renderer needs. `visible_total` is the census minus every
    held-out match: the header says "N of M matched shown", and a control-arm
    agent must never read an M that includes a scar it was not shown. None (no
    census) stays None, which is not a zero."""
    held = sum(1 for x in dispositions if x.kind == HELD_OUT)
    return RenderInputs(
        full=[x.match.scar for x in dispositions if x.kind == FULL],
        demoted=[(x.match.scar, DEMOTION_PROSE[x.reason])
                 for x in dispositions if x.kind == DEMOTED],
        block=[x.match.scar for x in dispositions if x.kind == BLOCK],
        visible_total=None if census_total is None else census_total - held)


def visible_matches(dispositions: list[Disposition]) -> list[ScarMatch]:
    """Only reminders delivered to the agent can supply shown row fields."""
    return [x.match for x in dispositions if x.kind in (FULL, DEMOTED, BLOCK)]


def row_fields(dispositions: list[Disposition]) -> dict:
    """Demotions concern shown matches. Assignment covers both arms, including
    hidden matches for which the shown-only armed_ids says nothing."""
    demoted = [x for x in dispositions if x.kind == DEMOTED]
    # Two selected files can share an id. Either rule can trigger a verdict,
    # independent of rank. Origin attribution still requires a unique match.
    armed = {x.match.scar.id for x in dispositions if x.assignment and x.match.scar.violation}
    return {
        "demoted_ids": [x.match.scar.id for x in demoted],
        "demotion_reasons": {str(x.match.scar.id): x.reason
                             for x in demoted if x.match.scar.id is not None},
        "holdout": {str(x.match.scar.id): x.assignment.as_row(x.match.scar.id in armed)
                    for x in dispositions if x.assignment and x.match.scar.id is not None},
    }


def unblock(dispositions: list[Disposition]) -> list[Disposition]:
    """The Windsurf fallback when the fire state cannot be remembered: a block
    could never be let through on retry, so nothing blocks and everything goes
    to the human only."""
    return [Disposition(x.match, SURFACE_ONLY, None, None) if x.kind == BLOCK else x
            for x in dispositions]
