"""Codex hook adapter: native payloads in, advisory Scar context out.

Codex exposes file edits as one apply_patch program in `tool_input.command`,
not as Claude Code's structured `file_path` and replacement fields. This
module keeps that wire-format translation separate while reusing the same
store, ranking, rendering, cooldown, and firing-log contracts.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .disposition import EDIT, dispose, render_inputs, row_fields
from .hooks import (
    CallSignals,
    _edit_origins,
    _matched_by_of,
    _emit,
    _log_firing,
    _log_violation_firing,
    _precheck_command_payload,
    read_payload,
    record_candidate_matches,
    _recently_fired,
    _session_notice_payload,
    _zero_hit_logging,
)
from .match import (
    armed_scar_ids_for_targets,
    find_violations_for_targets,
    rank_census_and_total_for_targets,
)
from .render import injection_context
from .store import ScarStore

RUNTIME = "codex"

_BEGIN = "*** Begin Patch"
_END = "*** End Patch"
_ADD = "*** Add File: "
_UPDATE = "*** Update File: "
_DELETE = "*** Delete File: "
_MOVE = "*** Move to: "


@dataclass(frozen=True)
class PatchTarget:
    path: str
    added_content: str
    # Ranking and verdicts see both ends of a move. Origin compares only
    # additions written here. None means a delete or a move source.
    written: str | None
    new_file: bool = False


def _merge_target(path: str, parts: list[PatchTarget]) -> PatchTarget:
    """Combine repeated directives and, after resolution, aliases of one path."""
    if len(parts) == 1 and parts[0].path == path:
        return parts[0]
    additions = "\n".join(p.added_content for p in parts if p.added_content)
    writes = [p.written for p in parts if p.written is not None]
    written = "\n".join(filter(None, writes)) if writes else None
    return PatchTarget(path, additions, written, new_file=any(p.new_file for p in parts))


def parse_apply_patch(command: str) -> list[PatchTarget]:
    """Parse Codex's apply_patch program into touched path/content pairs.

    Only added lines are content signals, matching Scar's unified-diff path.
    Deletes still return their path so path/symbol anchors can surface. A move
    touches both names. Unknown directives fail closed *inside the parser*;
    the hook then fails open by emitting no context.
    """
    if not isinstance(command, str):
        return []
    lines = command.strip().splitlines()
    if len(lines) < 3 or lines[0] != _BEGIN or lines[-1] != _END:
        return []

    targets: dict[str, list[PatchTarget]] = {}
    kind: str | None = None
    path: str | None = None
    move_to: str | None = None
    added: list[str] = []

    def flush() -> None:
        if path is None:
            return
        content = "\n".join(added)
        written = None if kind == "delete" or move_to is not None else content
        targets.setdefault(path, []).append(
            PatchTarget(path, content, written, new_file=kind == "add"))
        if move_to is not None:
            targets.setdefault(move_to, []).append(PatchTarget(move_to, content, content))

    for line in lines[1:-1]:
        directive = next(
            ((name, line[len(prefix):].strip())
             for prefix, name in ((_ADD, "add"), (_UPDATE, "update"),
                                  (_DELETE, "delete"))
             if line.startswith(prefix)),
            None,
        )
        if directive is not None:
            flush()
            kind, path = directive
            if not path:
                return []
            move_to = None
            added = []
            continue
        if line.startswith(_MOVE):
            if kind != "update" or move_to is not None:
                return []
            move_to = line[len(_MOVE):].strip()
            if not move_to:
                return []
            continue
        if line == "*** End of File":
            continue
        if line.startswith("*** "):
            return []
        if path is None:
            if line.strip():
                return []
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif kind == "add" and line:
            return []

    flush()
    return [_merge_target(path, parts) for path, parts in targets.items()]


def _targets(payload: dict) -> tuple[ScarStore | None, list[tuple[Path, str]],
                                     dict[str, PatchTarget]]:
    """The store, the usual matching inputs, and the writes by repo-relative path."""
    tool_input = payload.get("tool_input", {})
    parsed = parse_apply_patch(tool_input.get("command", ""))
    if not parsed:
        return None, [], {}

    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    store = ScarStore.discover(cwd)
    if store is None:
        return None, [], {}

    resolved: dict[Path, list[PatchTarget]] = {}
    for target in parsed:
        candidate = Path(target.path)
        candidate = candidate if candidate.is_absolute() else cwd / candidate
        candidate = candidate.resolve()
        try:
            rel = candidate.relative_to(store.root)
        except ValueError:
            continue
        resolved.setdefault(rel, []).append(target)
    by_path = {str(rel): _merge_target(str(rel), parts) for rel, parts in resolved.items()}
    targets = [(store.root / rel, part.added_content) for rel, part in by_path.items()]
    return store, targets, by_path


def pretool() -> int:
    payload = read_payload("codex-pretool", needs=frozenset({"cwd", "tool_input.command"}))
    if payload is None:
        return 0
    tool_name = payload.get("tool_name")
    if tool_name == "Bash":
        return _precheck_command_payload(payload, runtime=RUNTIME)
    if tool_name != "apply_patch":
        return 0

    store, targets, writes = _targets(payload)
    if store is None or not targets:
        return 0
    firing, broken = store.scan()
    matches, census, distinct_total = rank_census_and_total_for_targets(
        store, targets, firing=firing)

    # One log read per target, however many scars matched it.
    recent_by_target: dict[str, set[int]] = {}

    def already_shown(match) -> bool:
        target = str((store.root / match.path).resolve())
        if target not in recent_by_target:
            recent_by_target[target] = _recently_fired(str(store.root), target)
        return match.scar.id is not None and match.scar.id in recent_by_target[target]

    decided = dispose(matches, EDIT, already_shown=already_shown)
    shown = render_inputs(decided, distinct_total)
    context = injection_context(shown.full, broken, store.scars_dir,
                                demoted=shown.demoted,
                                matched_total=shown.visible_total)
    if context:
        _emit("PreToolUse", context)

    fields = row_fields(decided)
    demoted_ids = set(fields["demoted_ids"])
    # #284: one row per path, so the reasons are sliced per row exactly
    # the way demoted_ids is, and the two can never disagree about which
    # ids a row carries.
    reasons = fields["demotion_reasons"]
    by_path: dict[str, list] = {}
    matches_by_path: dict[str, list] = {}
    for match in matches:
        by_path.setdefault(match.path, []).append(match.scar)
        matches_by_path.setdefault(match.path, []).append(match)
    # #279/#310: read once per apply_patch; every per-path row below is
    # the same call, so they share one id and one context size.
    signals = CallSignals.from_payload(payload, RUNTIME)
    for rel_path, scars in by_path.items():
        target = str((store.root / rel_path).resolve())
        row_ids = [s.id for s in scars if s.id in demoted_ids]
        part = writes.get(rel_path)
        origins = {}
        if part is not None and part.written is not None:
            origins = _edit_origins(store, firing, rel_path, scars, part.written,
                                    tool_name, new_file=part.new_file)
        _log_firing(store, target, scars,
                    violation_origin=origins,
                    demoted_ids=row_ids,
                    demotion_reasons={str(i): reasons[str(i)] for i in row_ids
                                      if str(i) in reasons},
                    # #286: THIS file's census, keyed the same way the
                    # rows are, so a row never carries another file's count.
                    matched=census.get(rel_path),
                    matched_by=_matched_by_of(matches_by_path[rel_path]),
                    runtime=RUNTIME, signals=signals,
                    anchor_kind="edit")
    if not matches and _zero_hit_logging():
        for target, _ in targets:
            # _targets already resolved every path and dropped anything
            # outside the store, so this key always exists in the census.
            _log_firing(store, str(target), [], runtime=RUNTIME,
                        matched=census.get(str(target.relative_to(store.root))),
                        signals=signals,
                        anchor_kind="edit")
    record_candidate_matches(store, runtime=RUNTIME, signals=lambda: signals,
                             targets=targets)
    return 0


def _tool_succeeded(response: object) -> bool:
    if isinstance(response, dict):
        code = response.get("exit_code")
        if isinstance(code, int):
            return code == 0
        if response.get("success") is True or response.get("status") == "completed":
            return True
        return False
    if not isinstance(response, str):
        return False
    for line in response.splitlines():
        if line.lower().startswith("exit code:"):
            try:
                return int(line.split(":", 1)[1].strip()) == 0
            except ValueError:
                return False
    return "Success. Updated the following files:" in response


def posttool() -> int:
    payload = read_payload("codex-posttool", needs=frozenset({"cwd", "tool_input.command"}))
    if payload is None:
        return 0
    if payload.get("tool_name") != "apply_patch":
        return 0
    if not _tool_succeeded(payload.get("tool_response")):
        return 0
    store, targets, _ = _targets(payload)
    if store is None or not targets:
        return 0
    armed = armed_scar_ids_for_targets(store, targets)
    violations = find_violations_for_targets(store, targets)
    # Nothing here was capable of producing a violation, so no verdict is
    # owed and the log must not grow on every unrelated edit in the repo.
    if not any(armed.values()) and not violations:
        return 0
    if violations:
        lines = [
            f"[{v.scar.id}] {v.scar.title}: {v.path} now contains code "
            "matching this scar's violation pattern, reconsider before "
            f"proceeding; run `scar why {v.path}` for the full record"
            for v in violations
        ]
        _emit("PostToolUse", "\n".join(lines))
    signals = CallSignals.from_payload(payload, RUNTIME)
    # Logged on the CLEAN path too (#293, the #277 mechanism reaching this
    # runtime). One row per PATH, not per apply_patch: a merged row would
    # let one file's verdict stand in for every file the patch touched.
    # A path with nothing armed owes nothing and is skipped, so the row
    # count still tracks edits where a violation was possible.
    owed = [p for p in armed if armed[p]] + [v.path for v in violations]
    for path in dict.fromkeys(owed):
        scoped = [v for v in violations if v.path == path]
        _log_violation_firing(
            store, str((store.root / path).resolve()), scoped,
            runtime=RUNTIME, signals=signals,
            armed_ids=armed.get(path, []))
    return 0


def session_notice() -> int:
    payload = read_payload("codex-session-notice", needs=frozenset({"cwd"}))
    if payload is None:
        return 0
    return _session_notice_payload(payload, verify_claude_hook=False)


HANDLERS = {
    "codex-pretool": pretool,
    "codex-posttool": posttool,
    "codex-session-notice": session_notice,
}
