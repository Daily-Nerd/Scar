"""Windsurf/Cascade hook adapter: Cascade JSON on stdin, exit code out.

Cascade has no additionalContext equivalent. On exit 0 stdout reaches the
Cascade UI only, never the model; the single channel into the agent's context
is a BLOCKING exit, which surfaces stderr and cancels the pending action. So
injection here is **block-once**: an armed scar that matches bounces the
action exactly once per (trajectory, scar, target), renders compactly on
stderr, and lets the identical retry straight through. Cost is one bounced
action per firing, the advisory posture bends, it does not break.

Two consequences shape everything below.

1. The precision bar is higher than the Claude Code tier. A false firing
   there spends tokens; here it cancels a user-visible action. Only
   content-signal matches (the pattern hit the edit, the symbol resolved, the
   command IS the mistake) may block. Path-proximity matches prove the file,
   not the act, they go to the UI on stdout and never block.
2. Fire-once state is file-based and self-expiring: Cascade gives no
   session-end signal to clean up on. `trajectory_id` already scopes a key to
   one conversation, so the TTL and the size cap are garbage collection, not
   semantics.

Same fail-open contract as hooks.py, with one addition: a block is only ever
emitted when the fire was durably recorded, because a block we cannot
remember bounces the same action forever.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .atomic import atomic_write_text
from .disposition import (
    BLOCK, HELD_OUT, SURFACE_ONLY, WINDSURF, dispose, render_inputs, row_fields,
    unblock, visible_matches,
)
from .hooks import (
    CallSignals,
    _edit_origins,
    _extract_edit_content,
    _log_firing,
    _log_violation_firing,
    MIGRATION_FAILURE_MESSAGE,
    SESSION_FORMAT,
    arm_resolver,
    has_format_version,
    record_hook_failure,
    record_candidate_matches,
    _matched_by_of,
    CASCADE_SHAPE,
    read_payload,
)
from .state import state_dir
from .match import (MatchCensus, armed_scar_ids, find_violations,
                    rank_and_census_for_edit)
from .render import compact_block, cut_total, rule_line
from .store import ScarStore

# NOT 2, which is what Cascade reads as "block". argparse also exits 2 on an
# unknown subcommand, so an older scar-cli reached through a committed
# .windsurf/hooks.json would bounce every single write with a usage message.
# The installed command maps this sentinel to 2 instead, leaving version skew
# to degrade into a silent no-op (Cascade: any other code -> action proceeds).
BLOCK_EXIT = 20

RUNTIME = "windsurf"

# What a Cascade payload tells us about ONE call: nothing (#310). It carries
# `trajectory_id` (one conversation) and `execution_id` (one agent turn), and
# neither identifies a single write or command: a turn can make several. Using
# either as `edit_id` would be worse than leaving it out, because the firing
# log reader collapses rows that share an `edit_id` (firing_log.call_identity, #250), so
# two real edits in one turn would be merged into one. There is no transcript
# path either. Every windsurf row therefore declares both keys absent, which is
# a host fact and is recorded as one rather than left to look like a row that
# simply forgot. The conversation id IS supplied, and goes into the row only as
# a hash (`CallSignals.from_cascade`, #547).

# Hours-scale, deliberately longer than a working session: the key is already
# scoped by trajectory_id, so expiry only bounds the file's growth. A
# conversation still alive past the TTL re-blocks once, which is the same cost
# as a new conversation.
FIRE_TTL_SECONDS = 24 * 3600
FIRE_STATE_MAX = 1000


def fire_state_path() -> Path:
    """Where block-once state lives, same state dir (and SCAR_STATE_DIR
    override) as the drafter markers and the firing log, so there stays one
    knob for all hook state."""
    return state_dir() / "cascade-fire-state.json"


def _load_fire_state() -> dict[str, float]:
    """Recorded fires that have not expired. Best-effort: a missing, corrupt,
    or unreadable file reads as empty, worst case a scar blocks once more
    than it strictly had to, never a crash.

    Keys are `s1:<bucket>|<scar id>|<target>` for blocks and
    `s1:h|<bucket>|<scar id>|<target>` for withheld blocks. The bucket comes
    from `CallSignals.bucket()`. An entry with NO format version was written
    before #547 under the raw `trajectory_id` (or the literal "unknown"). This
    module owns the file, so it removes those itself: they are not returned
    and, if there were any, the file is rewritten without them on this call.
    An entry with any version, including one a newer scar wrote, is left
    alone. They would have been rewritten away within the TTL anyway; this is
    the difference between "leaves with the next block" and "is gone now".

    Concurrency: the cleanup is a read-modify-write, so it can drop an entry a
    concurrent `_remember_fired` just added. Not merged on write, on purpose:
    `_remember_fired` is the same load-modify-write with no lock ("last replace
    wins", atomic.py), the cleanup runs only when legacy keys exist (once per
    machine in practice), and a lost entry costs one repeated block, the
    effect already accepted for this file."""
    path = fire_state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    cutoff = time.time() - FIRE_TTL_SECONDS
    filed = {k: v for k, v in raw.items()
             if isinstance(k, str) and has_format_version(k, ":")}
    if len(filed) != len(raw):
        try:
            atomic_write_text(path, json.dumps(
                {k: v for k, v in filed.items() if isinstance(v, (int, float))}))
        except Exception as exc:
            record_hook_failure("fire-state-migration", exc,
                                message=MIGRATION_FAILURE_MESSAGE)
    return {k: v for k, v in filed.items()
            if isinstance(v, (int, float)) and v >= cutoff}


def _remember_fired(keys: list[str]) -> bool:
    """Record `keys` as fired. Returns whether the write actually landed,
    the caller blocks ONLY on True, because an unrecordable fire means the
    retry would bounce again, and again, with no way out for the user.

    Written through atomic_write_text, as gc.truncate_firing_log is: a
    concurrent hook run can never observe a half-written state file.
    """
    now = time.time()
    state = _load_fire_state()
    state.update({k: now for k in keys})
    if len(state) > FIRE_STATE_MAX:
        newest = sorted(state.items(), key=lambda kv: -kv[1])[:FIRE_STATE_MAX]
        state = dict(newest)
    path = fire_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(state))
    except Exception:
        return False
    return True


def _block_text(scars: list, matched_total: int | None = None) -> str:
    """What the agent reads on the bounced action. Compact tier only, this
    renders as an error in the Cascade UI, and the agent needs the constraint,
    not the essay. When the fatigue cap cut matches, the closing line says so
    in a clause (#321); no census, or one that shows no cut, changes nothing."""
    cut = cut_total(len(scars), matched_total)
    shown = "" if cut is None else f"{len(scars)} of {cut} matched shown. "
    return (
        f"Scar blocked this action once, {len(scars)} scar(s) record why it "
        "went wrong before. Read them, then retry: the identical action goes "
        "through, informed.\n\n"
        + compact_block(scars)
        + f"\n\n{shown}Full records in .scars/ (`scar why <path>`).")


def _fire_key(bucket: str, scar_id: int | None, target: str, *, held_out: bool = False) -> str:
    """`bucket` is `CallSignals.bucket()`: the hashed session key, or the shared
    no-session bucket. Never the raw trajectory id. The key starts with the
    format version, which is how `_load_fire_state` tells it from an old one."""
    namespace = "h|" if held_out else ""
    return f"{SESSION_FORMAT}:{namespace}{bucket}|{scar_id}|{target}"


def _respond(store: ScarStore, target: str,
             matches: list, census: MatchCensus | None = None,
             anchor_kind: str | None = None, *,
             signals: CallSignals, edit: tuple[list, dict] | None = None) -> int:
    """The shared tail of both pre-hooks: decide, render, log, exit.

    `anchor_kind` is what tells the two pre-hooks apart on disk (#294). They
    share this tail and therefore share a row shape, so without it a blocked
    command and a blocked edit are indistinguishable to `scar stats`."""
    if not matches:
        return 0
    fired = _load_fire_state()
    trajectory = signals.bucket()
    decided = dispose(matches, WINDSURF, arm_of=arm_resolver(store, signals),
                      already_shown=lambda m: _fire_key(trajectory, m.scar.id, target) in fired)
    # Only an actual block can turn a retry into a human-facing UI line.
    # A withheld retry stays silent and is counted once in its own namespace,
    # leaving the normal block available if the study is switched off.
    fresh = []
    keys = []
    for decision in decided:
        if decision.kind in (BLOCK, HELD_OUT):
            key = _fire_key(trajectory, decision.match.scar.id, target,
                            held_out=decision.kind == HELD_OUT)
            if key not in fired:
                fresh.append(decision)
                keys.append(key)
    if keys and not _remember_fired(keys):
        decided = unblock(decided)
        fresh = []
    for x in decided:
        if x.kind == SURFACE_ONLY:
            m = x.match
            # UI-only channel: the model never sees exit-0 output, so this is a
            # note for the human, not injection. Kept to one line per scar.
            print(f"scar [#{m.scar.id}] {m.scar.title}, {rule_line(m.scar.body)}")
    if not fresh:
        return 0
    shown = render_inputs(decided, census.total if census else None)
    if shown.block:
        # Detect the cap before excluding withheld matches from the header.
        # A UI line or a withheld slot alone never means the cap cut anything.
        capped = shown.visible_total if census and census.total > len(matches) else None
        print(_block_text(shown.block, capped), file=sys.stderr)

    # Only blocks reached the model. Withheld matches can supply origin
    # evidence for a later verdict. UI-only matches contribute to neither.
    origins = {}
    if edit is not None:
        firing, tool_info = edit
        rules = [d.match.scar for d in fresh]
        origins = _edit_origins(store, firing, matches[0].path, rules, tool_info, "pre_write_code")
    _log_firing(store, target, shown.block, runtime=RUNTIME, block_capable=bool(shown.block),
                violation_origin=origins, holdout=row_fields(fresh)["holdout"],
                signals=signals,
                matched=census, anchor_kind=anchor_kind,
                matched_by=_matched_by_of(visible_matches(fresh)))
    return BLOCK_EXIT if shown.block else 0


def pre_write_code(payload: dict) -> int:
    tool_info = payload.get("tool_info") or {}
    target = tool_info.get("file_path")
    if not target:
        return 0
    store = ScarStore.discover(Path(target))
    if store is None:
        return 0
    firing, _broken = store.scan()  # one directory pass, not two (#186)
    written = _extract_edit_content(tool_info)
    matches, census = rank_and_census_for_edit(store, Path(target), written, firing=firing)
    signals = CallSignals.from_cascade(payload, RUNTIME)
    rc = _respond(store, target, matches, census,
                  anchor_kind="edit", signals=signals, edit=(firing, tool_info))
    record_candidate_matches(store, runtime=RUNTIME,
                             signals=lambda: signals,
                             targets=[(target, written)])
    return rc


def pre_run_command(payload: dict) -> int:
    tool_info = payload.get("tool_info") or {}
    command = str(tool_info.get("command_line") or "")
    if not command:
        return 0
    store = ScarStore.discover(Path(tool_info.get("cwd") or os.getcwd()))
    if store is None:
        return 0
    from .match import rank_and_census_for_command
    firing, _broken = store.scan()
    matches, census = rank_and_census_for_command(store, command, firing=firing)
    signals = CallSignals.from_cascade(payload, RUNTIME)
    rc = _respond(store, command, matches, census,
                  anchor_kind="command", signals=signals)
    record_candidate_matches(store, runtime=RUNTIME,
                             signals=lambda: signals,
                             command=command)
    return rc


def post_write_code(payload: dict) -> int:
    """Violation tripwire on the edit that already landed. Post-hooks cannot
    block in Cascade (exit 2 is pre-hooks only), so this is the human channel
    plus the firing log, which is what keeps `scar stats` honest about
    fired-then-violated for this runtime."""
    tool_info = payload.get("tool_info") or {}
    target = tool_info.get("file_path")
    if not target:
        return 0
    store = ScarStore.discover(Path(target))
    if store is None:
        return 0
    try:
        rel_path = str(Path(target).resolve().relative_to(store.root))
    except ValueError:
        return 0
    armed = armed_scar_ids(store, rel_path)
    violations = find_violations(store, rel_path, _extract_edit_content(tool_info))
    # Nothing here was capable of producing a violation, so no verdict is owed
    # and the log must not grow on every unrelated edit in the repo.
    if not armed and not violations:
        return 0
    for v in violations:
        print(f"scar VIOLATION [#{v.scar.id}] {v.scar.title}, {v.path} now "
              f"matches this scar's violation pattern; `scar why {v.path}`")
    # Logged on the CLEAN path too (#293, the #277 mechanism reaching this
    # runtime). Silence from this hook must be distinguishable from a clean
    # verdict, and it only can be if a clean run leaves a row behind.
    _log_violation_firing(store, target, violations, runtime=RUNTIME,
                          signals=CallSignals.from_cascade(payload, RUNTIME), armed_ids=armed)
    return 0


EVENTS = {"pre_write_code": pre_write_code, "pre_run_command": pre_run_command,
          "post_write_code": post_write_code}


def cascade_hook() -> int:
    payload = read_payload(
        "cascade-hook", CASCADE_SHAPE,
        hint="scar cascade-hook expects a Cascade hook payload on stdin (it is "
             "run by Windsurf, not by hand). Wire it with: "
             "scar hook install --runtime windsurf")
    if payload is None:
        # tty, or a payload rejected at the boundary (#514): not an event we
        # act on. Past this line `agent_action_name` is a str or absent.
        return 0
    handler = EVENTS.get(payload.get("agent_action_name"))
    if handler is None:
        return 0
    return handler(payload)
