"""scar: the CLI. Thin argparse layer; all logic lives in the library.

Adding a command = one _cmd_* function + one subparser block. Commands that
read scars resolve the store once via _require_store; commands return exit
codes (0 ok, 1 user-visible failure) and never raise to the shell.
"""

from __future__ import annotations

import argparse
import enum
import json
import os
import re
import sys
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version as _dist_version
from pathlib import Path
from typing import Callable

from rich_argparse import RichHelpFormatter

from .disposition import PULL, dispose, render_inputs
from .firing_log import (
    VIOLATION_ORIGINS, VIOLATION_ORIGIN_VERSION, call_identity, can_be_judged,
    held_out_ids, holdout_entries, read_firing_log_and_rollups,
)
from .holdout_stats import holdout_block as _holdout_block, holdout_deliveries
from .lint import Finding, _is_redos_prone, lint_text, render_fit_findings
from .record import apply_amendment, escape_display, render_fit
from .match import (
    _armed_candidates,
    _diff_targets,
    _violation_lines,
    find_violations_for_diff,
    rank_and_census_for_edit,
    rank_diff_with_total,
    rank_matches_for_diff,
    rank_matches_for_paths,
)
from .model import ParseError, Scar, UnreadableValue, parse_scar_text
from .evidence import _git, unreachable_evidence
from .orphan import (
    GitError,
    anchors_all_dead,
    build_repo_context,
    detect_orphans,
    detect_partial_rot,
    detect_revivals,
    detect_symbol_drift,
    still_orphaned,
    unchecked_symbol_scars,
    unchecked_symbol_verdicts,
    UncheckedVerdicts,
)
from .reanchor import (
    dead_symbol_anchors,
    format_reanchor_note,
    propose_path_reanchors,
    propose_symbol_reanchors_for_scar,
)
from .render import injection_context, label_line, rule_line
from .renames import (anchor_rewrites_text, apply_anchor_rewrites, apply_rename_fix,
                      rename_rewrites)
from .actor import Actor, resolve_actor
from .store import (CandidateNotRemoved, OutsideCandidates, PreparedAmendment, RootRefused, ScarStore, SignedRecordWouldChange, UnrecordedRewrite,
                    check_active_rewrite, init_scars, read_scar, read_scar_text, sanitize_signal_text,
                    slugify)
from .tally import Rolled, Tally, collapse, placed, repo_key as tally_repo_key
from .violation_evidence import is_violation_summary
from . import clock, config, hosts, output, signedpromote


NO_STORE_MESSAGE = "no .scars/ directory found (walked up to repo root). Run: scar init"


def _refuse(args, message: str, *, stderr: bool = False) -> int:
    """An early exit that has no result to report. What it says follows the
    channel the command was bound to (#481), never a flag read again here: on
    the machine channel it is `{"error": message}` (SPEC section 9), so a
    consumer that asked for machine output never has to parse prose, except
    for --review-queue whose output is a plain markdown file. ``stderr`` is for
    a refusal a person has always read on stderr (a bad option value): the
    human channel keeps it there, byte for byte, and the machine channel
    still answers on stdout. Every error of a command that has ``machine_when``
    goes through here (#494), never through ``output.say`` or a bare stderr
    print. Returns the exit code."""
    if output.bound() == Channel.MACHINE.value:
        if getattr(args, "review_queue", False):
            output.machine(message)
        else:
            output.machine(json.dumps({"error": message}, indent=2))
    elif stderr:
        print(message, file=sys.stderr)
    else:
        output.say(message)
    return 1


def _store_for(args) -> ScarStore | None:
    """THE place a command's store is chosen (#535); no other code calls
    ScarStore.discover for an invocation (tests/test_store_owner.py). With
    `--root` it is exactly `<root>/.scars` and nothing is searched. Without
    one it is the nearest store upward from the start the command declared
    when it was registered (`store_hint`, e.g. the path being checked), else
    from the cwd, as it always was."""
    root = getattr(args, "root", None)
    if root is not None:
        return ScarStore.pinned(root)
    hint = getattr(args, "store_hint", None)
    return ScarStore.discover((hint(args) if hint else None) or Path.cwd())


def _no_store_message(args) -> str:
    """Only an unpinned lookup can find no store: `--root` raises RootRefused
    from ScarStore.pinned, which says why (#535)."""
    return NO_STORE_MESSAGE


def _outside_root(args, store: ScarStore, raws) -> str | None:
    """Under `--root`, the refusal for the first path that resolves outside
    it or cannot be resolved at all (a NUL byte, a loop), else None. Without
    `--root` there is no root to be outside of."""
    if getattr(args, "root", None) is None:
        return None
    for raw in raws:
        try:
            target = (store.root / raw).resolve()
        except (OSError, RuntimeError, ValueError):
            return f"path {raw!r} cannot be resolved, refused under --root {store.root}"
        if store.contain(raw) is None:
            return f"path {raw} resolves to {target}, outside --root {store.root}"
    return None


def _require_store(args) -> ScarStore | None:
    """The store, or None after reporting its absence on the command's channel."""
    store = _store_for(args)
    if store is None:
        _refuse(args, _no_store_message(args))
    return store


def _has_git_history(repo: Path) -> bool:
    """True iff the repo has at least one commit. `git rev-parse --verify HEAD`
    fails both outside git and in a zero-commit repo, either way there is
    nothing for harvest to mine, so init keeps its legacy two-line output."""
    import subprocess
    try:
        return subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"],
                              capture_output=True).returncode == 0
    except OSError:
        return False


def _cmd_init(args) -> int:
    from .store import EXAMPLE_SEED, EXAMPLE_SEED_NAME
    fresh = not (Path.cwd() / ".scars").is_dir()
    scars = init_scars(Path.cwd())
    # Example seed (#136 item 3): FRESH init only, the user deleting it is a
    # decision, not damage, so re-running init never resurrects it.
    seeded = False
    if fresh and not getattr(args, "no_seed", False):
        example = ScarStore(root=Path.cwd(), scars_dir=scars).ensure_candidates_dir() / EXAMPLE_SEED_NAME
        example.write_text(EXAMPLE_SEED, encoding="utf-8")
        seeded = True
    has_history = _has_git_history(Path.cwd())
    data = {"scars": str(scars), "seeded": seeded,
            "example": EXAMPLE_SEED_NAME, "has_history": has_history}

    def plain():
        output.say(output.fmt("initialized {} (README.md, template.md, candidates/)", scars))
        output.say("convention: new scars -> candidates/, humans promote via `scar promote`")
        if seeded:
            output.say(output.fmt(
                "seeded a worked example: candidates/{} (read once, delete anytime; "
                "--no-seed skips)",
                EXAMPLE_SEED_NAME))
        if has_history:
            output.say("next steps (this repo has minable history):")
            output.say("  preview candidates:  scar harvest --top-k 10")
            output.say("  write top drafts:    scar harvest --write 5  (-> .scars/candidates/, review + promote)")
            output.say("  wire your agent:     scar hook install        (Claude Code)")
            output.say("                       scar hook install --git  (any agent, git-native)")

    output.render(data=data, tty=lambda: _init_rich(data), plain=plain)
    return 0


def _dead_path_text(finding, anchor: str) -> str:
    """One dead path anchor's display text, 'renamed: old -> new' when git
    resolved an unambiguous, currently-tracked rename target (#109), else the
    bare anchor (plain dead, e.g. deleted-not-renamed)."""
    target = finding.renamed.get(anchor)
    return f"renamed: {anchor} -> {target}" if target else anchor


def _dead_anchor_summary(finding) -> str:
    """Shared rendering of a finding's dead anchors, used by both orphan and
    partial-rot surfaces so the two never drift on how a dead anchor reads."""
    dead = []
    if finding.dead_path_anchors:
        dead.append("paths: " + ", ".join(
            _dead_path_text(finding, p) for p in finding.dead_path_anchors))
    if finding.dead_pattern_anchors:
        dead.append("patterns: " + ", ".join(f"/{p}/" for p in finding.dead_pattern_anchors))
    # Symbol anchors that resolve nowhere (#337, #343 for partial rot).
    dead_symbols = finding.dead_symbol_anchors
    if dead_symbols:
        dead.append("symbols: " + ", ".join(
            f"{s} no longer resolves" for s in dead_symbols))
    # Dead top-level alternation branches (#213). getattr: OrphanFinding has no
    # such field, an all-dead scar's branches are moot, and the summary is
    # shared with the orphan surface.
    branches = getattr(finding, "dead_pattern_branches", None)
    if branches:
        dead.append("pattern branches: " + ", ".join(f"/{b}/" for b in branches))
    return "; ".join(dead)


def _violation_migration_hint(finding) -> str:
    """Appended when a finding's dead anchors include a pattern (#156): a
    zero-match pattern is ALWAYS reported as rot, never silently 'armed',
    but a pattern meant to guard against REINTRODUCTION (healthy when absent)
    has a proper home in the violation: field, where re-adding the forbidden
    shape is logged instead of the anchor reading dead."""
    if not finding.dead_pattern_anchors:
        return ""
    return (", hint: a pattern that guards against reintroduction (healthy "
            "when absent) belongs in violation:, not anchors")


def _orphan_reason(finding) -> str:
    """Human description of why a finding is an orphan, distinguishes a scar
    with NO anchors (protects nothing) from one whose every anchor went dead."""
    if (not finding.dead_path_anchors and not finding.dead_pattern_anchors
            and not finding.dead_symbol_anchors):
        return "no anchors, scar protects nothing"
    return ("all anchors dead (" + _dead_anchor_summary(finding) + ")"
            + _violation_migration_hint(finding))


def _partial_rot_reason(finding) -> str:
    """Human description of partial rot, which specific anchors went dead while
    the scar keeps firing on its survivors (#35)."""
    return ("partial rot, dead anchor(s) (" + _dead_anchor_summary(finding) + ")"
            + _violation_migration_hint(finding))


def _symbols_unchecked_text(ids, files=()) -> str:
    """One-per-run note that orphan detection kept symbol-anchored scars alive
    without checking them (#337). The per-file lint warning already says to
    install the extra; this says what orphan detection did about it. A scar
    without an id is named by its file (#492)."""
    listed = ", ".join([f"#{i}" for i in ids] + list(files))
    return (f"orphan detection could not check the symbol anchors of scar(s) "
            f"{listed} without the [symbols] extra, so it counted them as live")


def _symbol_drift_reason(finding) -> str:
    """Human description of symbol drift, a symbol anchor that still resolves
    by name but whose body shape changed since the scar's evidence commit."""
    pct = round(finding.similarity * 100)
    return f"{finding.symbol} ~{pct}% similar since {finding.sha[:7]}"


# ---------------------------------------------------------------------------
# Rich renderers (Issue #78). These run ONLY on a real tty, never under capsys
# or when piped, where the legacy plain output is the byte-preserved contract.
# They consume the same structured data the --json branch emits (or, for check/
# why, the parsed Scar objects) so the three surfaces never drift in substance.
# ---------------------------------------------------------------------------
_TYPE_STYLE = {"deadend": "red", "fence": "yellow", "landmine": "magenta"}


def _type_label(t: str):
    return output.styled(_TYPE_STYLE.get(t, "white"), t)


def _styled_line(line: str, styles=()) -> output.Markup:
    """One line of a builder as rich text. The words are the builder's, none
    added and none dropped; a known leading label (after any indent) gets a
    style. The line is data, never markup (scar 31)."""
    body = line.lstrip()
    for label, style in styles:
        if body.startswith(label):
            return output.block([line[:len(line) - len(body)],
                                 output.styled(style, label), body[len(label):]], sep="")
    return output.plain(line)


# One owner of what a command says (#429). A builder returns a `_Report`: the
# lines before a table, the table's rows as structured fields, and the lines
# after it. The plain renderer formats each row into its line; the terminal
# renderer puts the SAME rows into a table. Neither reads anything the report
# did not return, so a field cannot reach one surface and miss the other.
@dataclass(frozen=True)
class _Report:
    before: tuple[str, ...] = ()
    rows: tuple = ()
    after: tuple[str, ...] = ()

    def plain_lines(self) -> list[str]:
        return [*self.before, *(r.line() for r in self.rows), *self.after]


@dataclass(frozen=True)
class _FindingRow:
    file: str
    level: str
    message: str

    def cells(self) -> tuple[str, ...]:
        return (self.file, self.level, self.message)

    def line(self) -> str:
        return f"{self.file}: {self.level}: {self.message}"


@dataclass(frozen=True)
class _ActiveRow:
    type: str
    id: int | None
    severity: str
    title: str
    file: str

    def cells(self) -> tuple[str, ...]:
        return (self.type, output.label(self.id, self.file), self.severity, self.title)

    def line(self) -> str:
        return (f"  [{self.type} {output.label(self.id, self.file)} | "
                f"{self.severity}] {self.title}")


def _init_rich(data: dict) -> None:
    fmt = output.fmt
    lines = [fmt("initialized [bold]{}[/] (README.md, template.md, candidates/)",
                 data["scars"]),
             fmt("convention: new scars -> [bold]candidates/[/], humans promote via "
                 "`scar promote`")]
    if data["seeded"]:
        lines.append(fmt("seeded a worked example: [bold]candidates/{}[/] "
                         "(read once, delete anytime; --no-seed skips)", data["example"]))
    if data["has_history"]:
        lines += ["", fmt("[bold]next steps[/] (this repo has minable history):"),
                  fmt("  preview candidates:  [cyan]scar harvest --top-k 10[/]"),
                  fmt("  write top drafts:    [cyan]scar harvest --write 5[/]  "
                      "(-> .scars/candidates/, review + promote)"),
                  fmt("  wire your agent:     [cyan]scar hook install[/]        (Claude Code)"),
                  fmt("                       [cyan]scar hook install --git[/]  (any agent, "
                      "git-native)")]
    output.show(output.panel(output.block(lines), title="scar init", border_style="green"))


def _promote_report(data: dict) -> _Report:
    """The lines `scar promote` reports, from its data. The plain and the
    terminal renderer both read this list (#429); the terminal only styles."""
    lines = [f"promoted -> {data['promoted']}",
             "  signed: a person's presence was proven" if data.get("signed")
             else "  not signed: no org in .scars/config.json"]
    if data["reviewer_from_git"]:
        lines.append(f"  reviewer: {data['reviewer']} (from git config)")
    if data.get("reviewer_case_warning"):
        lines.append(f"  warning: --reviewer '{data['reviewer_given']}' differs from git "
                     f"user.name '{data['git_user_name']}' only by case \u2014 pick one "
                     "spelling or author identity drifts (#182)")
    if data["born_orphan"]:
        lines.append("  advisory: this scar's anchors resolve to nothing in the current "
                     "tree (born orphan-detected) \u2014 confirm the anchors are right")
    return _Report(before=tuple(lines))


def _amend_report(data: dict) -> _Report:
    """The line `scar promote` reports for an amendment (#528). A separate
    branch from the new-scar lines, which stay as they were."""
    suffix = " (signed)" if data["signed"] else ""
    return _Report(before=(f"amended scar {data['id']}: {data['amended']} "
                           f"(from candidates/{data['candidate']}){suffix}",))


def _amend_plain(data: dict) -> None:
    for line in _amend_report(data).plain_lines():
        output.say(line)


def _amend_rich(data: dict) -> None:
    output.show(output.panel(
        output.block(_styled_line(ln, (("amended", "green"),))
                     for ln in _amend_report(data).before),
        title="scar promote", border_style="green", fit=True))


_PROMOTE_STYLES = (("promoted", "green"), ("not signed:", "yellow"),
                   ("advisory:", "yellow"), ("warning:", "yellow"))


def _promote_plain(data: dict) -> None:
    for line in _promote_report(data).plain_lines():
        output.say(line)


def _promote_rich(data: dict) -> None:
    output.show(output.panel(
        output.block(_styled_line(ln, _PROMOTE_STYLES) for ln in _promote_report(data).before),
        title="scar promote", border_style="green", fit=True))


def _harvest_rich(repo_name: str, total: int, result: dict) -> None:
    # Text (not markup) for candidate lines, they carry literal [brackets]
    # that rich markup would eat (same trap the recall lines hit in daimon).
    from rich.text import Text
    fmt = output.fmt
    output.show(output.panel(
        fmt("{} raw candidate(s) \u2014 curation required, expect ~13% precision", total),
        title=fmt("scar harvest \u2014 {}", repo_name), border_style="cyan"))
    for key, title, _fmt in _HARVEST_SECTIONS:
        output.say(fmt("[bold]{}[/] ({})", title, len(result[key])))
        for c in result[key]:
            output.show(Text(_harvest_line(key, c)))
        output.say(fmt(""))


def _harvest_top_rich(repo_name: str, total: int, top) -> None:
    from rich.text import Text
    fmt = output.fmt
    output.show(output.panel(
        fmt("top {} of {} raw, cross-section by raw score \u2014 "
            "curation required, expect ~13% precision", len(top), total),
        title=fmt("scar harvest \u2014 {}", repo_name), border_style="cyan"))
    for key, c in top:
        output.show(Text(_harvest_line(key, c)))


def _agent_doctor_rich(lines) -> None:
    from rich.text import Text
    body = Text()
    for i, line in enumerate(lines):
        if i:
            body.append("\n")
        bad = ("missing" in line or "not found" in line or "no-op" in line
               or "internal failure" in line)
        body.append(line, style="yellow" if bad else "")
    output.show(output.panel(body, title="scar agent doctor", border_style="cyan"))


def _status_report(data: dict) -> _Report:
    """The lines `scar status` reports, from its data (#429)."""
    c = data["counts"]
    head = (f"{data['scars_dir']}: {c['active']} active, "
            f"{c['candidates']} candidate(s) pending review"
            + (f" ({c['amendments']} amending an active scar)" if c["amendments"] else ""))
    lines = [head]
    rows = tuple(_ActiveRow(s["type"], s["id"], s["severity"], s["title"], s["file"])
                 for s in data["active"])
    for s in data["challenged"]:
        lines.append(f"  [challenged {s['type']} {output.label(s['id'], s['file'])}] {s['title']}")
    amending = set(data["amendments"])
    for name in data["candidates"]:
        lines.append(f"  {'amendment' if name in amending else 'candidate'}: {name}")
    for s in data["review_due"]:
        lines.append(f"  REVIEW DUE [{s['type']} {output.label(s['id'], s['file'])}] review_after "
                     f"{s['review_after']} \u2014 re-verify, then update the date or archive")
    for r in data["firing_review"]:
        lines.append(f"  REVIEW DUE [{r['type']} {output.label(r['id'], r['file'])}] {r['reason']}")
    lines.extend(_candidate_lines(data.get("candidate_activity", [])))
    lines.append(f"  {c['orphan_detected']} orphan-detected (firing, anchors gone), "
                 f"{c['orphaned']} orphaned (persisted), "
                 f"{c['partial_rot']} partial-rot (firing, \u22651 anchor dead)")
    for o in data["orphan_detected"]:
        lines.append(f"    orphan-detected [{output.label(o['scar_id'], o['file'])}] {o['reason']}")
    for s in data["orphaned"]:
        lines.append(f"    orphaned [{s['type']} {output.label(s['id'], s['file'])}] {s['title']}")
    for pr in data["partial_rot"]:
        lines.append(f"    partial-rot [{output.label(pr['scar_id'], pr['file'])}] {pr['reason']}")
    if data["broken"]:
        lines.append(f"  WARNING: {len(data['broken'])} unparseable or unreadable (can NEVER fire): "
                     + ", ".join(data["broken"]))
    return _Report(before=(head,), rows=rows, after=tuple(lines[1:]))


_STATUS_STYLES = (("[challenged", "dim"), ("candidate:", "cyan"), ("amendment:", "cyan"), ("REVIEW DUE", "yellow"),
                  ("orphan-detected", "red"), ("orphaned", "dim"),
                  ("partial-rot", "yellow"), ("WARNING:", "bold red"))


def _status_plain(data: dict) -> None:
    for line in _status_report(data).plain_lines():
        output.say(line)


def _status_rich(data: dict) -> None:
    report = _status_report(data)
    output.show(output.panel(_styled_line(report.before[0]), title="scar status", fit=True))
    if report.rows:
        output.show(output.table(
            "Active scars",
            [("type", {"overflow": "fold"}), ("id", {"justify": "right", "overflow": "fold"}),
             ("severity", {"overflow": "fold"}), ("title", {"overflow": "fold"})],
            [[output.styled(_TYPE_STYLE.get(r.type, "white"), r.type), *r.cells()[1:]]
             for r in report.rows],
            show_edge=False, expand=False))
    for line in report.after:
        output.say(_styled_line(line, _STATUS_STYLES))


def _lint_report(data: dict) -> _Report:
    """The lines `scar lint` reports, from its data (#429). Order is the
    contract: findings, then each advisory family, then the summary."""
    rows = tuple(_FindingRow(f["file"], f["level"], f["message"]) for f in data["findings"])
    lines = []
    for o in data["orphans"]:
        lines.append(f"WARNING orphan-detected: scar {output.label(o['scar_id'], o['file'])} \u2014 {o['reason']}")
    # partial rot (#35): firing scars with a dead anchor among live ones.
    # Advisory by default; --fail-partial-rot opts into a blocking gate.
    # --fail-orphans does not imply it (the two gates are independent).
    for pr in data["partial_rot"]:
        lines.append(f"HINT partial-rot: scar {output.label(pr['scar_id'], pr['file'])} \u2014 {pr['reason']} "
                     "\u2014 re-anchor to restore full coverage")
    # revives_if (#205): an ARCHIVED scar whose resurrection condition
    # matches the tree again. Advisory: lint reports it
    # and never re-arms the scar itself.
    for r in data["revivals"]:
        lines.append(f"HINT revives-if: scar {output.label(r['scar_id'], r['file'])} is archived but its "
                     f"revives_if predicate /{r['predicate']}/ matches the tree again "
                     "\u2014 review for re-promotion")
    # symbol drift (#99): a symbol anchor that still resolves by name but
    # whose body shape changed since the evidence commit. Advisory only.
    for d in data["symbol_drift"]:
        lines.append(f"HINT symbol-drift: scar {output.label(d['scar_id'], d['file'])} \u2014 {d['symbol']} "
                     f"~{round(d['similarity'] * 100)}% similar since {d['sha'][:7]} "
                     "\u2014 re-verify the scar still describes this symbol")
    # reverse hint: persisted-orphaned scars whose anchors resolve again
    for h in data["reverse_hints"]:
        lines.append(f"HINT: scar {output.label(h['id'], h['file'])} is marked orphaned but its anchors live "
                     f"again; run scar reactivate {h['id'] if h['id'] is not None else h['file']} "
                     "--reason ... to make it fire again")
    if data["symbols_unchecked"] or data.get("symbols_unchecked_files"):
        lines.append("HINT symbols-unchecked: "
                     + _symbols_unchecked_text(
                         data["symbols_unchecked"],
                         data.get("symbols_unchecked_files", [])))
    # firing-count review (#274): the count is the signal, so print it
    # even though the scar is otherwise healthy.
    for r in data["firing_review"]:
        lines.append(f"WARNING firing-review: scar {output.label(r['scar_id'], r['file'])} \u2014 {r['reason']}")
    lines.extend(line.lstrip() for line in _candidate_lines(data.get("candidate_activity", [])))
    if data["shallow_clone"]:
        lines.append("note: shallow clone \u2014 evidence-reachability check skipped "
                     "(actions/checkout defaults to depth 1; use fetch-depth: 0)")
    for ue in data["unreachable_evidence"]:
        lines.append(f"WARNING evidence-unreachable: scar {output.label(ue['scar_id'], ue['file'])} \u2014 commit "
                     f"{ue['sha']} {ue['reason']}, not reachable from HEAD")
    for row in data.get("promotion", []):
        lines.append(f"promotion: scar {output.label(row['scar_id'], row['file'])}: {row['state']}")
    lines.append(f"lint: {data['files']} file(s), {data['failed']} with errors, "
                 f"{len(data['orphans'])} orphan(s), {len(data['partial_rot'])} partial-rot, "
                 f"{len(data['unreachable_evidence'])} unreachable-evidence, "
                 f"{len(data['firing_review'])} firing-review")
    return _Report(rows=rows, after=tuple(lines))


_LINT_STYLES = (("WARNING", "yellow"), ("HINT symbol-drift:", "magenta"),
                ("HINT", "cyan"), ("note:", "dim"))


def _lint_plain(data: dict) -> None:
    for line in _lint_report(data).plain_lines():
        output.say(line)


def _lint_rich(data: dict) -> None:
    report = _lint_report(data)
    if report.rows:
        output.show(output.table(
            "Lint findings",
            [("file", {"overflow": "fold"}), ("level", {"overflow": "fold"}),
             ("message", {"overflow": "fold"})],
            [[r.file, output.styled("red" if r.level == "error" else "yellow", r.level),
              r.message] for r in report.rows],
            show_edge=False))
    verified = {f"promotion: scar {output.label(r['scar_id'], r['file'])}: {r['state']}": r["state"] == "verified"
                for r in data.get("promotion", [])}
    for line in report.after:
        if line in verified:
            output.say(_styled_line(
                line, (("promotion:", "green" if verified[line] else "yellow"),)))
        elif line.startswith("lint: "):
            output.say(_styled_line(
                line, (("lint:", "red" if data["failed"] else "green"),)))
        else:
            output.say(_styled_line(line, _LINT_STYLES))


def _check_rich(label: str, hits, violations=()) -> None:
    fmt = output.fmt
    if not hits:
        output.say(fmt("[green]no scars anchored to[/] {}", label))
    else:
        for s in hits:
            title = fmt("{} #{} · severity: {} · confidence: {}",
                        _type_label(s.type), s.id, s.severity, s.confidence)
            output.show(output.panel(s.body[:200].strip(), title=title,
                                     subtitle=fmt("[bold]{}[/]", s.title),
                                     title_align="left"))
    for v in violations:
        output.say(fmt("[red]VIOLATION[/] scar #{} on {}: {}", v.scar.id, v.path, v.scar.title))


def _why_rich(rel: str, records) -> None:
    fmt = output.fmt
    if not records:
        output.say(fmt("[green]no recorded pain for[/] {}", rel))
        return
    output.say(fmt("[bold]History of pain for[/] {}", rel))
    for f, s in records:
        title = fmt("{} {} #{} \u2014 {}", output.bracketed(s.status), _type_label(s.type),
                    s.id, s.title)
        output.show(output.panel(s.body[:300].strip(), title=title,
                                 subtitle=fmt("[dim]{}[/]", f.name), title_align="left"))


def _violation_note(entry: dict) -> str:
    """The violations text of one per_scar entry, shared by every renderer.
    Empty when the scar could be judged and nothing was observed."""
    violations = entry["violations"]
    parts = []
    if violations is None:
        commands = entry["command_count"]
        rest = entry["count"] - commands
        if not entry["count"]:
            why = "no recorded firing"
        elif not rest:
            why = "shown only before commands, tripwires are checked on edits"
        else:
            if not entry["armed_unknown"]:
                why = "no tripwire when fired"
            elif entry["armed_unknown"] == rest:
                why = "rows too old to say"
            else:
                why = "no tripwire or rows too old to say"
            if commands:
                why += f" ({commands} more shown before commands)"
        parts.append(f"violations: not measurable, {why}")
    elif violations:
        parts.append(f"violations: x{violations}")
    if entry["violations_unmatched"]:
        parts.append(f"unmatched violations: x{entry['violations_unmatched']}")
    return "; ".join(parts)


def _wants_tripwire_note(entries) -> bool:
    """Whether the advice to add a tripwire applies to any of these per_scar
    entries. It cannot help a scar shown only before commands (#571)."""
    return any(e["violations"] is None
               and not (e["count"] and e["command_count"] == e["count"])
               for e in entries)


NOT_MEASURABLE_NOTE = (
    "note: a scar is judged only when it carries a violation: regex at the time "
    "it fires; `scar agent skill` explains how (Arming a Violation Tripwire)"
)


def _stats_rich(data: dict) -> None:
    fmt = output.fmt
    most = "#" + str(data["most_fired"]) if data["most_fired"] is not None else "(none yet)"
    output.show(output.panel(
        fmt("{} firing(s) recorded \u2014 {}\nmost-fired: {} · last fired: {}",
            data["total_firings"], data["repo"], most, data["last_fired"] or "(never)"),
        title="scar stats", fit=True))
    if data["per_scar"]:
        rows = []
        for e in data["per_scar"]:
            row = [fmt("#{}", e["id"]), str(e["count"])]
            if note := _violation_note(e):
                row[1] = fmt("{} ({})", e["count"], note)
            rows.append(row)
        output.show(output.table(
            "Per-scar firing counts",
            [("id", {"justify": "right"}), ("firings", {"justify": "right"})],
            rows, show_edge=False, expand=False))
    if data["never_fired"]:
        output.say(fmt("[yellow]never fired:[/] {}",
                       ", ".join(f"#{i}" for i in data["never_fired"])))
    # Health first (#237): if the instrument is disconnected the stages below
    # cannot be believed, so the reader must meet that before the numbers.
    for line in _health_lines(data):
        output.say(fmt("[red]{}[/]", line) if data["instrument_disconnected"]
                   else output.plain(line))
    # The three measurement stages (#214). These must stay in step with the
    # plain renderer, shipping them to one branch only is how #225 happened.
    for line in _stage_lines(data, _observed_violations(data["compliance"]),
                             data["total_firings"]):
        output.say(output.plain(line))
    if _wants_tripwire_note(data["per_scar"]):
        output.say(fmt("[dim]{}[/]", NOT_MEASURABLE_NOTE))
    for adv in data.get("advisories", []):
        output.say(fmt("[red]advisory:[/] scar #{} accounts for {}% of firings \u2014 {}",
                       adv["id"], int(adv["share"] * 100), adv["note"]))
    output.say(fmt("[dim]{}[/]", RETRIEVAL_FLOOR_NOTE))
    output.say(fmt("[dim]note: firing + violation counts \u2014 whether the agent honored an "
                   "injected scar is unobservable from inside the hook[/]"))


def _stats_all_repos_rich(data: dict, log_path: Path) -> None:
    fmt = output.fmt
    output.show(output.panel(
        fmt("{} repo(s) recorded in {}", len(data["repos"]), log_path),
        title="scar stats --all-repos", fit=True))
    for g in data["repos"]:
        rows = []
        for e in g["per_scar"]:
            row = [fmt("#{}", e["id"]), str(e["count"])]
            if note := _violation_note(e):
                row[1] = fmt("{} ({})", e["count"], note)
            rows.append(row)
        output.show(output.table(
            fmt("{} \u2014 {} firing(s)", g["repo"], g["total_firings"]),
            [("id", {"justify": "right"}), ("firings", {"justify": "right"})],
            rows, show_edge=False, expand=False))
        for line in _health_lines(g):
            output.say(fmt("  [red]{}[/]", line) if g["instrument_disconnected"]
                       else fmt("  {}", line))
        for line in _stage_lines(g, _observed_violations(g["compliance"]),
                                 g["total_firings"]):
            output.say(fmt("  {}", line))
    output.say(fmt("[dim]note: ids are per-repo \u2014 the same number in two repos "
                   "is two different scars[/]"))
    if _wants_tripwire_note(e for g in data["repos"] for e in g["per_scar"]):
        output.say(fmt("[dim]{}[/]", NOT_MEASURABLE_NOTE))
    output.say(fmt("[dim]{}[/]", RETRIEVAL_FLOOR_NOTE))


def _gc_rich(data: dict, *, days: int, max_firings: int, state_dir: Path) -> None:
    fmt = output.fmt
    verb, fverb = ("would remove", "would drop") if data["dry_run"] else ("removed", "dropped")
    output.show(output.panel(
        fmt("{} {} stale marker(s) (older than {}d)\n"
            "{} {} firing-log line(s) (kept newest {})\n"
            "[dim]{}[/]",
            verb, data["removed_markers"], days,
            fverb, data["dropped_firings"], max_firings, state_dir),
        title="scar gc (dry-run)" if data["dry_run"] else "scar gc", fit=True))

    candidates = data["candidates"]
    if candidates:
        output.show(output.table(
            "Candidates pending review (oldest first)",
            ["name", ("age (days)", {"justify": "right"})],
            [[c["name"], str(c["age_days"])] for c in candidates],
            show_edge=False, expand=False))
        output.say(fmt("[dim]review with `scar promote <path>` or delete rejected files[/]"))
    else:
        output.say(fmt("[dim]0 candidates pending review[/]"))

    for line in _gc_rollup_lines(data):
        output.say(fmt("{}", line))

    for line in _fp_log_lines(data["fp_log"]):
        # soft_wrap: the path and the mv hint must stay copy-pasteable.
        output.say(fmt("[dim]{}[/]", line), soft_wrap=True)


def _gc_rollup_lines(data: dict) -> list[str]:
    """What happened to the counts of the trimmed rows, plain and rich."""
    if data["rollup_unreadable"]:
        return [f"nothing trimmed: {data['rollup_unreadable']} rollup row(s) this "
                "version of Scar cannot read, left as they are; upgrade Scar"]
    if data["log_busy"]:
        return ["nothing trimmed: the firing log kept changing, run scar gc again"]
    if not data["dropped_firings"]:
        return []
    verb = "would be kept" if data["dry_run"] else "kept"
    return [f"{data['folded_firings']} firing(s) from those lines {verb} as per-scar "
            "counts (scar stats)"]


def _fp_log_lines(fp_log: dict) -> list[str]:
    """The fp-log lines `scar gc` prints, shared by plain and rich output:
    count plus path (#341), then a move hint while a pre-#341 in-repo file
    is still around. gc never moves it; the human runs the command."""
    import shlex

    if fp_log["present"]:
        lines = [f"fp-log: {fp_log['lines']} line(s), {fp_log['size']} byte(s) "
                 f"in {fp_log['path']}: drafter-precision instrument data, "
                 "not auto-cleaned"]
    else:
        lines = [f"fp-log: not present ({fp_log['path']})"]
    # TODO(#341): drop the legacy hint one release after 0.25.x.
    legacy = fp_log.get("legacy")
    if legacy:
        lines.append(f"legacy fp-log.txt ({legacy['lines']} line(s)) is still in the "
                     f"repo; move it: mv {shlex.quote(legacy['path'])} "
                     f"{shlex.quote(fp_log['path'])}")
    return lines


def _orphan_rich(findings, partial) -> None:
    fmt, ref = output.fmt, output.ref
    if not findings:
        output.say(fmt("[green]no orphan-detected scars[/]"))
    else:
        for of in findings:
            output.say(fmt("[red]orphan-detected[/] {} {}", ref(of.scar_id, of.file),
                           _orphan_reason(of)))
        output.say(fmt("[bold]{}[/] orphan(s) detected \u2014 review, then "
                       "`scar orphan --apply --id N --reason ...` to persist",
                       len(findings)))
    for pr in partial:
        output.say(fmt("[yellow]partial-rot[/] {} {}", ref(pr.scar_id, pr.file),
                       _partial_rot_reason(pr)))
    if partial:
        output.say(fmt("[bold]{}[/] partial-rot \u2014 advisory; re-anchor the dead "
                       "anchor(s). Not an orphan (still firing on survivors).",
                       len(partial)))


def _repo_context(store):
    """Tracked-file context for orphan detection, or None when git is unavailable
    (not a repo / git failed). Callers skip orphan detection on None rather than
    treating an absent tree as 'every scar orphaned', a false CI gate (#91)."""
    try:
        return build_repo_context(store.root)
    except GitError:
        return None


def _firing_reviews(store):
    """Scars whose firing count crossed their review threshold (#274).

    Reads the machine-global firing log through the same reader `stats` uses,
    so dedup (#250) and the blanket per-line tolerance (landmine #12) apply
    here too. Never raises: an unreadable log means "nothing to escalate",
    never a broken `status` or `lint`.
    """
    try:
        from .hooks import firing_log_path
        from .review import firing_reviews
        rolled = Rolled()
        records = _read_firing_log(firing_log_path(), rolled=rolled)
        return firing_reviews(store, records, rolled)
    except Exception:
        return []


def _candidate_activity(store, ctx, breadth_by_file: dict | None = None) -> list[dict]:
    """Per pending candidate, how often the shared matcher matched it on this
    machine (#536), for `status`, `lint` and the review queue. Reads the
    candidate-activity log through its one reader, which never raises: a
    missing or unreadable log reads as zeros, i.e. "no data here", and the
    entries are still listed. An unreadable config.json gives a null
    threshold (lint reports the config error itself). `breadth_by_file`
    reuses what lint already measured."""
    from .firing_log import (candidate_activity_measured, candidate_activity_path,
                             read_candidate_activity)
    from .match import anchor_breadth
    from .review import candidate_activity
    try:
        cfg = config.load(store.scars_dir)
    except config.ConfigError:
        cfg = None

    def breadth_of(scar, rel):
        found = (breadth_by_file[rel] if breadth_by_file is not None and rel in breadth_by_file
                 else anchor_breadth(scar, ctx, rel))
        return None if found is None else [b._asdict() for b in found]

    return candidate_activity(store, read_candidate_activity(candidate_activity_path()),
                              store.pending_candidates(), cfg, breadth_of,
                              measured=candidate_activity_measured())


def _candidate_lines(entries: list[dict]) -> list[str]:
    """One plain line per candidate with matches. The count is shared-matcher
    matches on any runtime, never a firing, and says so by its name."""
    lines = []
    for e in entries:
        if e.get("not_measured"):
            lines.append(f"  candidate {e['file'].removeprefix('candidates/')}: "
                         "not measured (Scar writes no state on this machine)")
            continue
        if not e["matched"]:
            continue
        line = (f"  candidate {e['file'].removeprefix('candidates/')}: matched "
                f"{e['matched']} times (first {(e['first_seen'] or '')[:10]}, "
                f"last {(e['last_seen'] or '')[:10]})")
        if e["over_threshold"]:
            line += f", threshold {e['threshold']}: promote or archive"
        if e["breadth"]:
            widest = max(e["breadth"], key=lambda b: b["share"])
            line += f"; broadest anchor covers {widest['share']:.0%} of tracked files"
        lines.append(line)
    return lines


def _review_due(store) -> list[tuple[Path, Scar]]:
    """Firing scars whose review_after date has passed. The one definition
    shared by `status` and `lint` so the two JSON surfaces cannot disagree."""
    today = clock.today()
    return [(f, s) for f, s in store.firing() if s.review_after and s.review_after < today]


def _review_due_json(store, due: list[tuple[Path, Scar]]) -> list[dict]:
    return [{"type": s.type, "id": s.id, "review_after": s.review_after,
             "file": store.rel(f)} for f, s in due]


def _md_code(text: str) -> str:
    """Render `text` as one inert markdown code span.

    The queue is posted as a GitHub issue body, and text read from a scar file
    is untrusted there: `@user` pings, `#7` autolinks, links and HTML render.
    Backslash and entity escapes do not stop mentions or issue links, so a code
    span is the only inert form. Whitespace runs (newlines included) collapse
    to one space so a value cannot break its row; the fence is one backtick
    longer than the longest run inside; a backtick at either edge gets one
    padding space (CommonMark strips one from each side)."""
    t = " ".join(str(text).split()) or "(empty)"
    longest = max((len(m) for m in re.findall(r"`+", t)), default=0)
    fence = "`" * (longest + 1)
    if t.startswith("`") or t.endswith("`"):
        t = f" {t} "
    return f"{fence}{t}{fence}"


def _review_queue_markdown(store, data: dict) -> str:
    """Markdown checklist of scars a human should look at, built from the SAME
    dict `lint --json` emits (#354). One row per scar, states merged. Only
    CI-usable signals: the firing log is machine-local and empty on a fresh
    checkout, so firing_review and never_fired are deliberately absent.

    Every value read from a scar file goes through `_md_code` (#362); the
    wording scar writes itself stays plain and never autolinks (`scar 7`, not
    `#7`). Only the id, title, a path and fixed state wording are printed. The
    `reason` strings in `data` embed anchor text and violation hints, so they
    are never used here, and the body and evidence are never read."""
    # Every row is keyed by the scar FILE (repo-relative, always present). The
    # id is only displayed when the scar has one: an id-less scar must still be
    # nameable, and a None key is neither printable nor sortable (#499).
    by_file: dict[str, Scar] = {store.rel(f): s for f, s in store.parsed()}

    states: dict[str, list[str]] = {}
    # (command text, plain tail). The command is rendered as a code span at
    # row-build time so an untrusted path is never spliced into a prebuilt span.
    cmds: dict[str, list[tuple[str, str]]] = {}

    def add(file: str, state: str, cmd: str, tail: str = "") -> None:
        if state not in states.setdefault(file, []):
            states[file].append(state)
        if (cmd, tail) not in cmds.setdefault(file, []):
            cmds[file].append((cmd, tail))

    for o in data["orphans"]:
        add(o["file"], "orphan (all anchors dead)", "scar reanchor")
    for pr in data["partial_rot"]:
        add(pr["file"], "partial rot (dead anchor among live ones)", "scar reanchor")
    for d in data["symbol_drift"]:
        add(d["file"], "symbol drift", "scar why <path>")
    for ue in data["unreachable_evidence"]:
        add(ue["file"], "evidence commit unreachable", "scar why <path>")
    for r in data["revivals"]:
        add(r["file"], "archived but revives_if matches again", "scar why <path>")
    for g in data.get("gates_refused", []):
        for file in g["files"]:
            add(file, f"--{g['gate']} cannot judge it without the [symbols] extra",
                "uv tool install 'scar-cli[symbols]'",
                " or pass --allow-unchecked-symbols")
    failed = set(data["failed_files"])
    for a in data.get("amendments", []):
        # An amendment shows on the row of the scar it would change, in fixed
        # wording plus the candidate's file name, which is a path and goes
        # through _md_code like every other one: nothing else the candidate
        # says reaches the issue. One that fails lint already has its own row,
        # keyed by the candidate file.
        if a["target_file"] is None or a["candidate"] in failed:
            continue
        if a["stale"]:
            add(a["target_file"], "amendment stale (scar changed since the draft)",
                f"scar amend {a['target_id']}", " after deleting the candidate")
        else:
            add(a["target_file"], "amendment pending",
                f"scar promote {Path(a['candidate']).name}")
    for rd in data["review_due"]:
        # `scar archive` takes an id; an id-less scar can only be read by path.
        cmd = ("scar why <path>" if rd["id"] is None
               else f"scar archive {rd['id']} --reason \"...\"")
        add(rd["file"], f"review_after {rd['review_after']} passed", cmd,
            " or bump review_after")

    # Pending candidates that the shared matcher keeps matching (#536): over
    # their threshold only, and never a threshold of 0 (off). The count is read
    # from this machine's log, so the rows are empty in CI by construction.
    cand_rows = [e for e in data.get("candidate_activity", []) if e["over_threshold"]]
    if not states and not data["failed_files"] and not cand_rows:
        return ""
    lines = []
    # Files with lint errors (unparseable, or parseable but failing an error
    # rule such as duplicate ids) come first and are keyed by relative path (a
    # broken file may have no usable id or title). Only
    # the path and fixed wording are printed, never lint messages or the body.
    for rel in sorted(data["failed_files"]):
        lines.append(f"- [ ] {_md_code(rel)}: file has lint errors. "
                     "Suggested: run `scar lint` locally and fix them")

    def order(file: str) -> tuple[bool, int, str]:
        sid = by_file[file].id if file in by_file else None
        return (sid is None, sid or 0, file)

    for file in sorted(states, key=order):
        found = by_file.get(file)
        if found:
            where = found.path_anchors[0] if found.path_anchors else Path(file).name
            who = f"scar {found.id}" if found.id is not None else "scar (no id)"
            title_md, where_md = _md_code(found.title), f"({_md_code(where)})"
            if found.id is None:
                where_md = f"({_md_code(file)})"
        else:
            where = ""
            who, title_md, where_md = "scar", "(scar not found)", f"({_md_code(file)})"
        cmd = "; ".join(
            _md_code(c.replace("<path>", where)) + tail for c, tail in cmds[file])
        lines.append(f"- [ ] {who} {title_md} {where_md}: "
                     f"{'; '.join(states[file])}. Suggested: {cmd}")
    for e in sorted(cand_rows, key=lambda e: e["file"]):
        name = e["file"].removeprefix("candidates/")
        row = (f"- [ ] candidate {_md_code(name)}: matched {e['matched']} times "
               f"(first {(e['first_seen'] or '')[:10]}, last {(e['last_seen'] or '')[:10]})")
        if e["breadth"]:
            widest = max(e["breadth"], key=lambda b: b["share"])
            row += f"; broadest anchor covers {widest['share']:.0%} of tracked files"
        promote = _md_code("scar promote " + name)
        archive = _md_code("scar archive " + name + ' --reason "..."')
        lines.append(f"{row}. Suggested: {promote}; {archive}")
    tail = ["", "Firing-log signals (firing review, never fired) are not included: "
                "the firing log is machine-local and empty in CI. Candidate match "
                "counts come from this machine's log and are empty in CI."]
    # GitHub rejects issue bodies over 65536 characters. Scar owns the cap so
    # no consumer has to: drop trailing rows and say how many were omitted.
    def omit_line(n: int) -> list[str]:
        return [f"... {n} more row(s) omitted to fit GitHub's issue body limit. "
                "Run `scar lint` locally for the full list."] if n else []

    kept = len(lines)
    while kept and len("\n".join(
            lines[:kept] + omit_line(len(lines) - kept) + tail)) + 1 > _QUEUE_BODY_LIMIT:
        kept -= 1
    return "\n".join(lines[:kept] + omit_line(len(lines) - kept) + tail) + "\n"


# Under GitHub's 65536-character issue body cap, with headroom.
_QUEUE_BODY_LIMIT = 65000


def _lint_gates_refused(args, verdicts) -> list[dict]:
    """The gates this run must refuse to judge (#492), one entry per gate, each
    naming the scars whose verdict rests on symbol anchors nobody could check.
    A gate that was not asked for, or that --allow-unchecked-symbols released,
    never refuses. The predicate belongs to orphan.py; this only formats it."""
    if getattr(args, "allow_unchecked_symbols", False):
        return []
    asked = (("fail-orphans", getattr(args, "fail_orphans", False), verdicts.orphans,
              "the orphan verdict"),
             ("fail-partial-rot", getattr(args, "fail_partial_rot", False),
              verdicts.partial_rot, "the partial-rot verdict"))
    refused = []
    for gate, on, scars, what in asked:
        if on and scars:
            refused.append({
                "gate": gate,
                "scar_ids": [u.scar_id for u in scars if u.scar_id is not None],
                "files": [u.file for u in scars],
                "files_without_id": [u.file for u in scars if u.scar_id is None],
                "reason": (f"cannot judge {what} of scar(s) "
                           + ", ".join(u.label for u in scars)
                           + " without the [symbols] extra. Install it "
                           "(scar-cli[symbols]) or pass --allow-unchecked-symbols "
                           "to count their symbol anchors as live."),
            })
    return refused


def _cmd_lint(args) -> int:
    store = _require_store(args)
    if store is None:
        return 1
    files = store._scar_files() + store.candidates()
    findings_by_file: list[tuple[str, list]] = []
    # Files, not findings: a file with several errors counts once, and the
    # cross-store duplicate-id errors below add to the same set.
    failed_files: set[str] = set()
    texts: dict[Path, str] = {}  # each file is read once; the loops below reuse it
    candidate_files = set(store.candidates())
    for f in files:
        try:
            if f in candidate_files:
                # The store's own test of "is this a candidate" (#394), the one
                # promote applies: a symlink pointing out is that file's error,
                # worded as promote words it, and the file is read no further.
                store.candidate_path(f)
            texts[f] = read_scar_text(f)
            findings = lint_text(texts[f])
        except (ParseError, OutsideCandidates) as exc:  # not valid UTF-8, or not a candidate
            findings = [Finding("error", str(exc))]
        except OSError as exc:  # cannot be opened (#501): the same per-file error
            findings = [Finding("error", f"cannot read the file: "
                                f"{exc.strerror or type(exc).__name__}")]
        rel = str(f.relative_to(store.root))
        findings_by_file.append((rel, findings))
        if any(fi.level == "error" for fi in findings):
            failed_files.add(rel)

    # Cross-store author drift (#182): the per-file rule in lint_text cannot
    # see a handle split ACROSS scars. Group every author by casefold; a fold
    # with >1 spelling gets a synthetic warning finding attached to its first
    # offending file, so plain/rich/--json renderers all inherit it for free.
    parsed_files: list[tuple[str, Scar]] = []
    for f in files:
        if f not in texts:
            continue  # unreadable: already reported above
        try:
            parsed_files.append((str(f.relative_to(store.root)),
                                 parse_scar_text(texts[f])))
        except ParseError:
            continue
    # Duplicate ids: two branches that each promote a candidate both compute
    # max id + 1, so after the second merge two scars share a number. Every
    # numbered scar file carrying a shared id gets the error, naming the others
    # and the next free id. Candidates are left out: promote overwrites their
    # id, they never fire, and lifecycle commands skip them, so an id on one
    # means nothing. Detection only: which scar keeps the number is a human
    # call, because firing-log rows and evidence notes already reference it.
    numbered = {str(f.relative_to(store.root)) for f in store._scar_files()}
    id_files: dict[int, list[str]] = {}
    for rel, parsed in parsed_files:
        if rel in numbered and parsed.id is not None:
            id_files.setdefault(parsed.id, []).append(rel)
    # An amendment file is only ever read from candidates/ (promote and the
    # review queue look nowhere else), so one placed among the numbered scars
    # is invisible to them and, with a status the table now accepts, would lint
    # clean: say where it belongs.
    for rel, parsed in parsed_files:
        if rel in numbered and parsed.is_amendment:
            findings_by_file.append((rel, [Finding(
                "error", "status: amendment outside .scars/candidates/: amendment "
                "files live only in candidates/, anywhere else nothing reads them; "
                "move it there (scar amend N writes it there)")]))
            failed_files.add(rel)
    shared = {i: rels for i, rels in id_files.items() if len(rels) > 1}
    if shared:
        next_free = store.next_id()
        for scar_id, rels in sorted(shared.items()):
            for rel in rels:
                others = ", ".join(r for r in rels if r != rel)
                findings_by_file.append((rel, [Finding(
                    "error", f"duplicate id {scar_id} also carried by {others}; "
                    f"renumber one of them (next free id is {next_free})")]))
                failed_files.add(rel)
    # #392: the downgrade guard. Signing is switched off by editing files (drop
    # the org, drop an act), so lint refuses that structurally. An unreadable
    # config is an error here, never "no org".
    from .lint import CONFIG_REL, downgrade_findings
    org = None  # an unreadable config is reported here, once; the amendment verdict reads it as no org
    try:
        cfg = config.load(store.scars_dir)
    except config.ConfigError as exc:
        findings_by_file.append((CONFIG_REL, [Finding("error", str(exc))]))
        failed_files.add(CONFIG_REL)
    else:
        org = cfg.org
        for problem in cfg.problems:
            # A bad preference key is reported, never allowed to block signing.
            findings_by_file.append((CONFIG_REL, [Finding("error", problem)]))
            failed_files.add(CONFIG_REL)
        numbered_scars = [(rel, parsed) for rel, parsed in parsed_files if rel in numbered]
        for rel, finding in downgrade_findings(numbered_scars, cfg, store.next_id()):
            findings_by_file.append((rel, [finding]))
            failed_files.add(rel)
    # #528: an amendment is judged against the scar it amends. Errors fail the
    # run like any other; a stale base is a warning, because the fix is a human
    # one (delete it, draft again). One verdict function, read by promote too.
    from .lint import amendment_findings, amendment_verdict, judged_amendment
    numbered_parsed = [(rel, parsed) for rel, parsed in parsed_files if rel in numbered]
    candidate_parsed = [(rel, parsed) for rel, parsed in parsed_files if rel not in numbered]
    unreadable_amendments = set(failed_files)  # lint_text already said why
    for rel, finding in amendment_findings(candidate_parsed, numbered_parsed, org):
        findings_by_file.append((rel, [finding]))
        if finding.level == "error":
            failed_files.add(rel)
    amendments = []
    for rel, cand in candidate_parsed:
        if not judged_amendment(cand) or rel in unreadable_amendments:
            continue
        carriers = [(r, sc) for r, sc in numbered_parsed if sc.id == cand.amends]
        verdict = amendment_verdict(cand, [sc for _, sc in carriers], org)
        amendments.append({"candidate": rel, "target_id": cand.amends,
                           "target_file": carriers[0][0] if len(carriers) == 1 else None,
                           "stale": verdict.stale})
    # #419: a candidate is measured as it will be promoted, with the id and
    # promoted_from promote will set. Active scars are never measured.
    for f in store.candidates():
        if f not in texts:
            continue  # unreadable: already reported above
        try:
            candidate = parse_scar_text(texts[f])
        except ParseError:
            continue  # lint_text already reported it as an error
        candidate_id = store.allocate_ids([f])[0]
        if candidate_id is not None:
            measured = store.as_promoted(f, candidate, candidate_id)
        else:
            # An amendment has no id: what is signed is the merged record,
            # under its target's id (#528). No unique target, nothing to measure.
            targets = store.amendment_target(candidate.amends) if candidate.amends else []
            if len(targets) != 1:
                continue
            measured = apply_amendment(targets[0][1], candidate)
        fit_findings = render_fit_findings(f.name, render_fit(measured))
        if fit_findings:
            findings_by_file.append((str(f.relative_to(store.root)), fit_findings))
    failed = len(failed_files)

    author_files: dict[str, dict[str, list[str]]] = {}
    for rel, parsed in parsed_files:
        for author in parsed.authors:
            author_files.setdefault(author.casefold(), {}).setdefault(
                author, []).append(rel)
    for spellings in author_files.values():
        if len(spellings) > 1:
            detail = "; ".join(
                f"'{sp}' in {', '.join(sorted(set(rels)))}"
                for sp, rels in sorted(spellings.items()))
            first = min(r for rels in spellings.values() for r in rels)
            findings_by_file.append((first, [Finding(
                "warning", "author identity drift across the store, "
                f"spellings differing only by case: {detail}")]))

    ctx = _repo_context(store)
    if ctx is None:
        orphans, partial, reverse_hints, drift, revivals = [], [], [], [], []
        unchecked, verdicts = [], UncheckedVerdicts()
    else:
        # Without the [symbols] extra, orphan detection keeps symbol-anchored
        # scars alive unchecked (#337); say so once for the run.
        unchecked = unchecked_symbol_scars(store)
        verdicts = unchecked_symbol_verdicts(store, ctx)
        orphans = detect_orphans(store, ctx, repo=store.root)
        partial = detect_partial_rot(store, ctx, repo=store.root)
        revivals = detect_revivals(store, ctx)
        # The same test reactivate applies (#442), so the hint never names a
        # move reactivate refuses (the scar's own file cannot vouch for it).
        reverse_hints = [(f, s) for f, s in store.parsed()
                         if s.status == "orphaned" and not still_orphaned(store, ctx, f, s)]
        drift = detect_symbol_drift(store, store.root)

    # Over-broad path anchors (#189): an anchor covering a large share of
    # tracked files carries almost no information about edit relevance,
    # field-measured driver of one-liner noise (75% of demoted showings)
    # and of F-inflation in the compliance metric (daimon #5: 97% of window
    # F from one whole-repo anchor). Warn at >=25% coverage: every measured
    # field offender (29-58%) trips it while deliberate guard anchors like
    # this repo's own `.scars/` (13%) stay quiet. Warning only, breadth is
    # sometimes intentional. Uses the SAME shared predicate as injection.
    # Floor: below ~20 tracked files a single file already exceeds 5%, so the
    # share is quantization noise, not breadth signal (the predicted
    # small-repo instability). Skip the check entirely rather than warn on it.
    # The measure is match.anchor_breadth (shared with status and the review
    # queue); it also covers pending candidates, so a broad draft is flagged
    # before it is promoted. Measured once here, reported at the two places
    # below that the findings have always appeared.
    from .match import BROAD_SHARE, anchor_breadth
    breadth_by_file: dict[str, list | None] = {}
    if ctx is not None:
        for rel, parsed in parsed_files:
            if parsed.fires or parsed.status == "candidate":
                breadth_by_file[rel] = anchor_breadth(parsed, ctx, rel)
    for rel, parsed in parsed_files:
        for b in breadth_by_file.get(rel) or []:
            if b.kind == "path" and b.share >= BROAD_SHARE:
                findings_by_file.append((rel, [Finding(
                    "warning", f"path anchor '{b.anchor}' matches "
                    f"{b.share:.0%} of tracked files ({b.covered}/{b.tracked}): "
                    "too broad to discriminate; narrow it to the "
                    "files the scar actually protects")]))

    # Three dead shapes (#325), all warnings: each is sometimes deliberate,
    # and an error would block promotion on a judgment call.
    if ctx is not None:
        from .match import _anchor_signal
        from .orphan import _path_anchor_live, _pattern_anchor_live

        # A violation that can never arm. The matcher arms a violation only
        # when _anchor_signal is positive on an edited PATH with empty content,
        # so this asks that same function over the tracked files rather than
        # restating it (lint and the hooks must not disagree). The scar's own
        # file is skipped, as it is in _armed_candidates (#148). `any` stops
        # at the first arming path, so only an unarmable scar pays for a full
        # sweep, and symbol anchors degrade to no signal without the extra.
        for rel, parsed in parsed_files:
            if not parsed.fires or not parsed.violation:
                continue
            if any(_anchor_signal(parsed, p, "", store.root)[0] > 0
                   for p in ctx.tracked_paths if p != rel):
                continue
            if (parsed.command_anchors and not parsed.path_anchors
                    and not parsed.symbol_anchors and not parsed.pattern_anchors):
                why = "command anchors never arm a violation"
            else:
                why = ("no path, symbol or path-matching pattern anchor "
                       "matches a tracked file")
            findings_by_file.append((rel, [Finding(
                "warning", f"violation can never arm: {why}; the violation "
                "regex is dead text until an anchor matches an edited path")]))

        # A candidate path anchor that points at nothing. Orphan and
        # partial-rot detection skip candidates, and promote only advises
        # afterwards, so say it while the candidate is still being read. The
        # code may not exist yet on purpose, hence a nudge and not an order.
        for rel, parsed in parsed_files:
            if rel in numbered:
                continue
            for anchor in parsed.path_anchors:
                if not _path_anchor_live(anchor, ctx.tracked_paths):
                    findings_by_file.append((rel, [Finding(
                        "warning", f"candidate path anchor '{anchor}' matches "
                        "no tracked file; before promotion, check the path "
                        "(a scar anchored to nothing never fires)")]))
            # The same for a pattern anchor, through the liveness check the
            # orphan scan uses (whole body, candidate's own file excluded so
            # it cannot vouch for itself). An uncompilable regex is already
            # a lint error; do not also call it dead.
            for pattern in parsed.pattern_anchors:
                try:
                    re.compile(pattern)
                except re.error:
                    continue
                if not _pattern_anchor_live(pattern, ctx, exclude_path=rel):
                    findings_by_file.append((rel, [Finding(
                        "warning", f"candidate pattern anchor /{pattern}/ "
                        "matches no tracked file; before promotion, check the "
                        "regex against the code it must catch (a scar anchored "
                        "to nothing never fires)")]))

        # Broad pattern anchors: the path-breadth rule above, applied to the
        # pattern anchors it ignores (see match.anchor_breadth for how a
        # pattern is counted). Anchors combine with OR, so a broad pattern
        # beside a narrow path anchor narrows nothing.
        for rel, parsed in parsed_files:
            for b in breadth_by_file.get(rel) or []:
                if b.kind == "pattern" and b.share >= BROAD_SHARE:
                    findings_by_file.append((rel, [Finding(
                        "warning", f"pattern anchor '{b.anchor}' matches "
                        f"{b.share:.0%} of tracked files ({b.covered}/{b.tracked}) "
                        "by path or content; too broad to discriminate, "
                        "narrow it to what the scar actually guards")]))

    # Firing-count review (#274): a scar that keeps firing without being
    # revised. Advisory like every other lifecycle signal here, only the
    # opt-in --fail-firing-review turns it into an exit code.
    reviews = _firing_reviews(store)
    review_due = _review_due(store)

    # evidence reachability (#43, scar #5): commit-SHA receipts that no longer
    # resolve from HEAD. None = shallow clone, reachability indeterminate → skip.
    unreachable = unreachable_evidence(store, store.root)
    shallow = unreachable is None
    if shallow:
        unreachable = []

    gates_refused = _lint_gates_refused(args, verdicts)

    data = {
        "files": len(files),
        "findings": [{"file": rel, "level": fi.level, "message": fi.message}
                     for rel, fs in findings_by_file for fi in fs],
        "orphans": [{"scar_id": of.scar_id, "file": of.file,
                    "reason": _orphan_reason(of)} for of in orphans],
        "partial_rot": [{"scar_id": pr.scar_id, "file": pr.file,
                         "reason": _partial_rot_reason(pr),
                         "dead_symbol_anchors": list(pr.dead_symbol_anchors)}
                        for pr in partial],
        "symbol_drift": [{"scar_id": d.scar_id, "file": d.file, "symbol": d.symbol,
                          "sha": d.sha, "similarity": d.similarity} for d in drift],
        "revivals": [{"scar_id": r.scar_id, "file": r.file, "predicate": r.predicate}
                     for r in revivals],
        "reverse_hints": [{"id": s.id, "file": store.rel(f)} for f, s in reverse_hints],
        "symbols_unchecked": [u.scar_id for u in unchecked if u.scar_id is not None],
        "symbols_unchecked_files": [u.file for u in unchecked if u.scar_id is None],
        "gates_refused": gates_refused,
        "firing_review": [{"scar_id": r.scar_id, "file": r.file, "count": r.count,
                           "threshold": r.threshold, "since": r.since,
                           "undated": r.undated, "folded_unplaced": r.folded_unplaced,
                           "reason": r.reason()}
                          for r in reviews],
        "shallow_clone": shallow,
        "unreachable_evidence": [{"scar_id": ue.scar_id, "file": ue.file, "sha": ue.sha,
                                  "reason": ue.reason}
                                 for ue in unreachable],
        "failed": failed,
        "failed_files": sorted(failed_files),
        "review_due": _review_due_json(store, review_due),
        "amendments": amendments,
        "candidate_activity": _candidate_activity(store, ctx, breadth_by_file),
    }
    if getattr(args, "verify_promotion", False):
        from .verify import verify_store
        # Reported, never a lint error: a runner without the verifier's local
        # trust setup can never produce `verified`, so gating on it would keep
        # CI permanently red.
        data["promotion"] = [
            {"scar_id": sc.id, "file": str(f.relative_to(store.root)), "state": state}
            for f, sc, state in verify_store(store)]

    if getattr(args, "review_queue", False):
        # Machine path: plain markdown, never rich, and empty stdout when the
        # queue is empty so a workflow can close its issue on `-s queue.md`.
        output.machine(_review_queue_markdown(store, data), end="")
    else:
        output.render(data=data, tty=lambda: _lint_rich(data),
                      plain=lambda: _lint_plain(data))

    if failed:
        return 1
    if orphans and getattr(args, "fail_orphans", False):
        return 1
    # #492: a gate must have checked every anchor kind its verdict rests on.
    # The verdict is in the report; a person also reads why on stderr, but the
    # machine channel keeps stderr empty on a failing exit (SPEC 9.6).
    if gates_refused:
        if output.bound() != Channel.MACHINE.value:
            for g in gates_refused:
                output.diagnostic(f"scar lint --{g['gate']}: {g['reason']}")
        return 1
    if partial and getattr(args, "fail_partial_rot", False):
        return 1
    if reviews and getattr(args, "fail_firing_review", False):
        return 1
    return 0


def _cmd_status(args) -> int:
    store = _require_store(args)
    if store is None:
        return 1
    active = [(f, s) for f, s in store.active() if s.fires]
    broken, cands = store.broken(), store.pending_candidates()
    amends = store.pending_amendments()
    challenged = [(f, s) for f, s in store.parsed() if s.fires and s.status == "challenged"]
    due = _review_due(store)

    # Orphans: detected (firing scars whose anchors all died, not yet persisted)
    # and persisted (already flipped to status: orphaned, invisible until now).
    ctx = _repo_context(store)
    if ctx is None:
        detected, partial = [], []
    else:
        detected = detect_orphans(store, ctx, repo=store.root)
        partial = detect_partial_rot(store, ctx, repo=store.root)
    persisted = [(f, s) for f, s in store.parsed() if s.status == "orphaned"]
    reviews = _firing_reviews(store)
    from .firing_log import candidate_activity_measured
    activity = _candidate_activity(store, ctx)

    data = {
        "scars_dir": str(store.scars_dir),
        "active": [{"type": s.type, "id": s.id, "severity": s.severity, "title": s.title,
                    "file": store.rel(f)} for f, s in active],
        "challenged": [{"type": s.type, "id": s.id, "title": s.title, "file": store.rel(f)}
                       for f, s in challenged],
        "candidates": [c.name for c in cands],
        # Additive (#528): the pending candidates that are amendments, so a
        # consumer can tell "promote into a new scar" from "change scar N".
        "amendments": [a.name for a in amends],
        "review_due": _review_due_json(store, due),
        # Count-based review trigger (#274), kept SEPARATE from review_due:
        # one is a date passing, the other is accumulated firings, and a
        # consumer that merges them cannot tell which obligation it is looking
        # at or what would discharge it.
        "firing_review": [{"type": r.type, "id": r.scar_id, "file": r.file, "count": r.count,
                           "threshold": r.threshold, "since": r.since,
                           "undated": r.undated, "folded_unplaced": r.folded_unplaced,
                           "reason": r.reason()}
                          for r in reviews],
        "orphan_detected": [{"scar_id": of.scar_id, "file": of.file,
                             "reason": _orphan_reason(of)} for of in detected],
        "orphaned": [{"type": s.type, "id": s.id, "title": s.title, "file": store.rel(f)}
                     for f, s in persisted],
        "partial_rot": [{"scar_id": pr.scar_id, "file": pr.file,
                         "reason": _partial_rot_reason(pr)} for pr in partial],
        "broken": [b.name for b in broken],
        # Additive (#536): shared-matcher matches per pending candidate on THIS
        # machine, never a firing count and never the firing log's. Local data:
        # empty on a fresh checkout and in CI.
        "candidate_activity": activity,
        "counts": {
            "active": len(active),
            "candidates": len(cands),
            "amendments": len(amends),
            "orphan_detected": len(detected),
            "orphaned": len(persisted),
            "partial_rot": len(partial),
            "broken": len(broken),
            "firing_review": len(reviews),
            # Over threshold among MEASURED entries; null, never 0, when Scar
            # writes no state here: a zero would read as "none over".
            "candidate_activity_over_threshold": (
                None if any(e.get("not_measured") for e in activity) or
                not candidate_activity_measured()
                else sum(1 for e in activity if e["over_threshold"])),
        },
    }

    output.render(data=data, tty=lambda: _status_rich(data),
                  plain=lambda: _status_plain(data))
    return 0


def _stdin_is_a_terminal() -> bool:
    """True when a person is driving this invocation. Never raises: a closed
    or replaced stdin has no isatty, and promote must not die over a question
    it can safely answer "no" to."""
    try:
        return sys.stdin.isatty()
    except Exception:
        return False


def _resolve_actor(store: ScarStore, explicit: str | None) -> Actor:
    """Who is running this command: the one resolution promote's reviewer and
    every lifecycle note stamp share (#442). --reviewer if given, else the git
    identity of whoever runs it. The source says how the name was had; a git
    identity with a terminal on stdin counts as a person at a keyboard (#308).
    stdin only, deliberately: `scar promote x > log` is still a human at a
    keyboard, so a redirected stdout must not read as unattended. An unset git
    identity resolves to nobody (promote then records no reviewer; a note is
    stamped unresolved). Nothing here checks anything: only a signed scar needs
    a presence touch, and the actor is a record, not a gate."""
    git_name = "" if explicit else _git(store.root, "config", "user.name").stdout.strip()
    return resolve_actor(explicit or "", git_name, interactive=_stdin_is_a_terminal())


def _resolve_candidate(store: ScarStore, arg: str) -> tuple[Path | None, str]:
    """An existing file path is taken as given (the store then refuses it if
    it lives outside candidates/); otherwise *arg* is a filename or unique
    substring among the candidates. Returns (path, error)."""
    given = Path(arg)
    if given.is_file():
        return given, ""
    matches = [c for c in store.candidates() if arg in c.name]
    if len(matches) != 1:
        opts = ", ".join(c.name for c in store.candidates()) or "(none)"
        return None, f"need exactly one candidate matching '{arg}'; have: {opts}"
    return matches[0], ""


def _cmd_promote(args) -> int:
    store = _require_store(args)
    if store is None:
        return 1
    # #377: validate EVERY file before promoting ANY. One refused file means
    # nothing moves, every refusal is reported, and the exit code is non-zero.
    targets: list[Path] = []
    problems: list[str] = []
    for arg in args.candidate:
        path, err = _resolve_candidate(store, arg)
        if path is None:
            problems.append(err)
            continue
        try:
            store.check_promotable(path)
        except ValueError as exc:
            problems.append(str(exc))
            continue
        targets.append(path)
    if targets and not problems:
        problems = _duplicate_amendments(targets)
    if targets and not problems:
        # Destinations too (#352 collisions), so no refusal can come mid-batch.
        _, problems = store.plan_promotions(targets)
    if problems:
        for line in problems:
            output.say(line)
        if targets:
            output.say(output.fmt(
                "nothing promoted: {} of {} file(s) refused",
                len(problems), len(args.candidate)))
        return 1
    # #392: an org in .scars/config.json means every promotion needs a person's
    # signature. A config that exists but cannot be read is a refusal, never "no
    # org": reading it as unsigned would turn signing off by accident.
    try:
        cfg = config.load(store.scars_dir)
    except config.ConfigError as exc:
        output.say(output.fmt("refusing to promote: {}", exc))
        return 1
    org = cfg.org
    if org is not None:
        # The repository must be in a state lint accepts, before any touch.
        problem = config.signing_problem(cfg, store.next_id())
        if problem:
            output.say(output.fmt("refusing to promote: {}", problem))
            return 1
    # Who vouches is resolved in one place (_resolve_actor), the same one every
    # other lifecycle write uses to say who did it (#442).
    actor = _resolve_actor(store, args.reviewer)
    reviewer, from_git, reviewer_source = actor.name, actor.from_git, actor.source
    amendments = _prepare_amendments(store, targets, actor, org)
    if amendments is None:
        return 1
    if org is not None:
        # Nothing that can be refused without a person is left for mid-batch,
        # and an amendment's target is judged before any touch (#528).
        try:
            signedpromote.preflight(store, org, [t for t in targets if t not in amendments],
                                    reviewer, reviewer_source,
                                    amendments=list(amendments.values()))
        except signedpromote.SignedPromoteError as exc:
            output.say(output.fmt("cannot sign: {}", exc))
            output.say("nothing promoted: no touch was requested")
            return 1
    if amendments and not _accept_amendments(store, amendments, args):
        return 1
    # A person may have sat at a prompt for minutes. Every target is read again
    # before the FIRST write, so the guard cannot stop a batch half-way for
    # anything that changed before now (#377).
    for prepared in amendments.values():
        try:
            store.ensure_unchanged(prepared)
        except (ValueError, OSError) as exc:
            output.say(output.fmt("{}", exc))
            output.say("nothing promoted: a scar changed while you were reading the diffs")
            return 1
    total = len(targets)
    for done, target in enumerate(targets):
        if org is not None:
            output.say(output.fmt("signing {} of {}: {}", done + 1, total, target.name))
        if target in amendments:
            rc, written = _amend_one(store, amendments[target], org)
        else:
            rc, written = _promote_one(store, target, args, reviewer, from_git,
                                       reviewer_source, org), False
        if rc:
            if org is not None or total > 1:
                # A batch is a guided queue: what was accepted stays promoted,
                # the rest stay candidates. A change landing in the instant
                # between the re-read above and a later write is the one refusal
                # that can still stop an unsigned batch part-way.
                output.say(output.fmt("promoted {} of {}", done + (1 if written else 0), total))
            return rc
    if org is not None:
        output.say(output.fmt("promoted {} of {}", total, total))
    return 0


def _amends_of(path: Path) -> int | None:
    """The scar id a candidate amends, None for a new scar or a file that
    cannot be read (check_promotable already refused those)."""
    try:
        return read_scar(path).amends
    except (ParseError, OSError):
        return None


def _duplicate_amendments(targets: list[Path]) -> list[str]:
    """Two amendments for one scar in a batch: the second is stale the moment
    the first is written, which would be mid-batch (#377), so it is refused up
    front (#528)."""
    seen: dict[int, Path] = {}
    problems = []
    for t in targets:
        amends = _amends_of(t)
        if amends is None:
            continue
        if amends in seen:
            problems.append(f"{seen[amends].name} and {t.name} both amend scar {amends}; "
                            "promote one and delete the other")
        else:
            seen[amends] = t
    return problems


def _prepare_amendments(store: ScarStore, targets: list[Path], actor: Actor,
                        org: str | None) -> dict[Path, PreparedAmendment] | None:
    """Every amendment of the batch built in memory and judged by the write
    gate, before the first diff or write (#377, #528). None after reporting a
    refusal."""
    out: dict[Path, PreparedAmendment] = {}
    for t in targets:
        if _amends_of(t) is None:
            continue
        try:
            prepared = store.prepare_amendment(t, actor, clock.today())
            if org is None:
                check_active_rewrite(prepared.target, prepared.new_text)
        except (ValueError, OSError, UnrecordedRewrite) as exc:
            output.say(output.fmt("refusing to promote {}: {}", t.name, exc))
            output.say("nothing promoted: the amendment was refused before any write")
            return None
        out[t] = prepared
    return out


def _accept_amendments(store: ScarStore, amendments: dict[Path, PreparedAmendment],
                       args) -> bool:
    """Show every diff, then get the yes an amendment needs: --yes, or a person
    at a terminal answering y/N for each. A no, or no way to ask, ends the run
    before the first write (#528)."""
    asking = not args.yes and _stdin_is_a_terminal()
    for p in amendments.values():
        scar_id = p.target_scar.id
        output.say(output.fmt(
            "amendment to scar {} ({}) from candidates/{}:", scar_id,
            escape_display(store.rel(p.target)),
            escape_display(p.candidate.name)))
        for line in p.diff:
            output.say(output.fmt("{}", line))
        if asking and not hosts.ask_yes_no(f"amend scar {scar_id} as shown?"):
            output.say(output.fmt(
                "nothing promoted: the amendment to scar {} was declined", scar_id))
            return False
    if not asking and not args.yes:
        output.say(output.fmt(
            "refusing to promote: {} amendment(s) change active scars and need a yes; "
            "run it in a terminal, or pass --yes after reading the diff above",
            len(amendments)))
        return False
    return True


def _amend_one(store: ScarStore, prepared: PreparedAmendment,
               org: str | None = None) -> tuple[int, bool]:
    """Write one amendment: (exit code, whether the scar was written). Under an
    org the same write carries a new act (_sign_in_place, so a refused or
    cancelled touch and a file changed during it write nothing) and the
    candidate is consumed only after that write. A candidate that cannot be
    removed after the write is reported as a leftover, never as a failure to
    amend: the scar changed."""
    signed = org is not None
    try:
        if signed:
            ok, refused = _sign_in_place(store, [_SignTarget(
                prepared.target_scar, prepared.target, prepared.original, prepared.new_text)])
            if not ok:
                for _scar_id, reason, _touch_spent in refused:
                    output.say(output.fmt("{}", reason))
                return 1, False
            store.consume_written(prepared.candidate)
            path = prepared.target
        else:
            path = store.commit_amendment(prepared)
        leftover = None
    except CandidateNotRemoved as exc:
        path, leftover = prepared.target, exc
    except (ValueError, OSError, UnrecordedRewrite, SignedRecordWouldChange) as exc:
        output.say(output.fmt("{}", exc))
        return 1, False
    data = {"amended": path.relative_to(store.root).as_posix(),
            "id": prepared.target_scar.id, "candidate": prepared.candidate.name,
            "signed": signed}
    output.render(data=data, tty=lambda: _amend_rich(data), plain=lambda: _amend_plain(data))
    if leftover is not None:
        rel = store.rel(prepared.candidate)
        output.say(output.fmt("{} (the scar is written; remove the leftover with: rm {})",
                              leftover, rel))
        return 1, True
    return 0, True


def _cmd_amend(args) -> int:
    """Draft an amendment to active scar N (#528): a candidate that carries its
    anchors, fields and fingerprint, written only under candidates/."""
    store = _require_store(args)
    if store is None:
        return 1
    try:
        path = store.write_amendment_candidate(args.id, clock.today())
    except ValueError as exc:
        output.say(output.fmt("{}", exc))
        return 1
    output.say(output.fmt(
        "wrote {}; edit it, replace authors, then run scar promote {}",
        path.relative_to(store.root).as_posix(), path.name))
    return 0


def _promote_one(store: ScarStore, target: Path, args, reviewer: str,
                 from_git: bool, reviewer_source: str | None,
                 org: str | None = None) -> int:
    try:
        if org is None:
            new_path = store.promote(target, reviewer=reviewer,
                                      reviewer_source=reviewer_source)
        else:
            new_path = signedpromote.promote_one(
                store,
                store.prepare_promotion(target, reviewer=reviewer,
                                        reviewer_source=reviewer_source),
                org)
    except (ValueError, signedpromote.SignedPromoteError) as exc:
        output.say(str(exc))
        return 1
    # Non-blocking advisory: a freshly promoted scar whose anchors already
    # resolve to nothing is born orphan-detected. Promote still succeeds, the
    # reviewer may anchor to code that does not exist yet on purpose.
    promoted = read_scar(new_path)
    ctx = _repo_context(store)
    born_orphan = ctx is not None and anchors_all_dead(promoted, ctx)
    rel = new_path.relative_to(store.root)
    # Explicit --reviewer differing from the git identity only by case is the
    # exact keystroke behind the field drift in #182, warn, don't block.
    git_name = _git(store.root, "config", "user.name").stdout.strip()
    case_warning = (args.reviewer and git_name and git_name != args.reviewer
                    and git_name.casefold() == args.reviewer.casefold())
    data = {"promoted": str(rel), "reviewer": reviewer or None,
            "reviewer_from_git": from_git, "born_orphan": born_orphan,
            "reviewer_case_warning": bool(case_warning),
            "reviewer_given": args.reviewer, "git_user_name": git_name,
            "signed": org is not None}

    output.render(data=data, tty=lambda: _promote_rich(data),
                  plain=lambda: _promote_plain(data))
    return 0


def _resign_result(args, scar_id: int, message: str, *, touch_spent: bool = False,
                   no_touch: bool = False) -> int:
    """One refusal or failure of `scar resign`, through the three output
    paths. `no_touch` adds the line that says nothing was asked of the person."""
    data = {"signed": False, "id": scar_id, "reason": message, "touch_spent": touch_spent}

    def plain():
        output.say(message)
        if no_touch:
            output.say("nothing was signed: no touch was requested")

    def tty():
        output.say(output.fmt("[red]not signed:[/] {}", message))
        if no_touch:
            output.say(output.fmt("[dim]no touch was requested[/]"))

    output.render(data=data, tty=tty, plain=plain)
    return 1


def _cmd_resign(args) -> int:
    """Sign the record of active scar N as it stands now (#425), replacing the
    act and receipt it carries. Every refusal that can be made without a person
    is made before the touch; the file is only ever written after the checker
    accepted the act."""
    store = _require_store(args)
    if store is None:
        return 1
    try:
        org = signedpromote.signing_org(store)
    except signedpromote.SignedPromoteError as exc:
        return _resign_result(args, args.id, f"refusing to resign: {exc}")
    try:
        path, scar = signedpromote.resign_target(store, args.id)
    except signedpromote.SignedPromoteError as exc:
        return _resign_result(args, args.id, str(exc))
    try:
        original = signedpromote.resign_preflight(store, org, path, scar)
    except signedpromote.SignedPromoteError as exc:
        return _resign_result(args, args.id, f"cannot sign: {exc}", no_touch=True)
    try:
        signedpromote.resign_one(store, org, path, original, original)
    except signedpromote.SignedPromoteError as exc:
        return _resign_result(args, args.id, str(exc), touch_spent=exc.touch_spent)
    rel = path.relative_to(store.root).as_posix()
    data = {"signed": True, "id": args.id, "path": rel}

    def plain():
        output.say(output.fmt("signed -> {}", rel))
        output.say("  a person's presence was proven")

    def tty():
        output.say(output.fmt("[green]signed[/] -> [bold]{}[/]", rel))
        output.say(output.fmt("a person's presence was proven"))

    output.render(data=data, tty=tty, plain=plain)
    return 0


def _hint_check(args) -> Path | None:
    """Where `check` has always started looking for its store when not pinned:
    the first path argument, but the cwd for --diff (the diff's own paths never
    chose a store)."""
    return None if args.diff or not args.path else Path(args.path[0]).resolve()


def _cmd_check(args) -> int:
    """CI gate for humans and CI (README). Accepts one or more paths, or a
    --diff (same union-of-changed-files discovery as `inject --diff`, #106).
    --exit-code turns a fire into a non-zero exit; without it, behavior is
    unchanged (always 0) so existing callers never regress (back-compat).
    --fail-violations is the narrower gate (#521): exit 1 only when a violation
    pattern tripped on the diff, never on a path match alone."""
    diff_text = None
    if args.overlap and args.diff:
        return _refuse(args, "--overlap works on path arguments, not --diff")
    if getattr(args, "fail_violations", False) and not args.diff:
        return _refuse(args, "--fail-violations needs --diff: only a diff is "
                             "checked against violation patterns")
    if args.diff:
        try:
            diff_text = Path(args.diff).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError):
            # ValueError covers NUL-byte paths; mirror inject's fallback so a
            # raw diff string on the command line works the same way.
            diff_text = args.diff

    if diff_text is not None:
        label = "diff"
    elif args.path:
        label = ", ".join(args.path)
    else:
        return _refuse(args, "check requires a path or --diff")
    store = _require_store(args)
    if store is None:
        return 1
    outside = _outside_root(
        args, store, [t for t, _c in _diff_targets(diff_text)] if diff_text is not None
        else args.path)
    if outside is not None:
        return _refuse(args, outside)
    # A directory query that stops at 10 silently drops scars, so overlap
    # defaults to all matches; an explicit --top-k is honored either way.
    top_k = (args.top_k if args.top_k is not None
             else sys.maxsize if args.overlap else 10)

    if diff_text is not None:
        matches = rank_matches_for_diff(store, diff_text, top_k=top_k)
        violations = find_violations_for_diff(store, diff_text)
    else:
        matches = rank_matches_for_paths(store, args.path, args.content or "",
                                         top_k=top_k, overlap=args.overlap)
        violations = []
    hits = [m.scar for m in matches]

    data = {
        "paths": [] if diff_text is not None else list(args.path),
        "scars": [{"type": s.type, "id": s.id, "severity": s.severity,
                   "confidence": s.confidence, "status": s.status, "title": s.title,
                   "body": s.body[:200]} for s in hits],
    }
    if diff_text is not None:
        # --diff mode only: violations is ALWAYS present ([] when none), a
        # separate, stronger signal from the ranked "scars" list (a scar can
        # fire on path-anchor proximity alone without its violation regex
        # ever matching the added content).
        data["violations"] = [{"scar_id": v.scar.id, "title": v.scar.title,
                                "path": v.path, "excerpt": v.excerpt} for v in violations]
    if diff_text is None and len(args.path) == 1:
        data["path"] = args.path[0]  # back-compat: single-path shape unchanged

    def plain():
        if not hits:
            output.say(output.fmt("no scars anchored to {}", label))
        else:
            for s in hits:
                output.say(label_line(s))
                output.say(output.fmt("  {}", s.body[:200].replace("\n", "\n  ")))
        for v in violations:
            output.say(output.fmt("VIOLATION scar #{} on {}: {}", v.scar.id, v.path, v.scar.title))

    output.render(data=data, tty=lambda: _check_rich(label, hits, violations), plain=plain)

    if getattr(args, "exit_code", False) and (hits or violations):
        return 1
    if getattr(args, "fail_violations", False) and violations:
        return 1
    return 0


def _sweep_rich(hits, summary: str) -> None:
    fmt = output.fmt
    for h in hits:
        output.say(fmt("{}:{}: [red]scar #{}[/] ({}): {}",
                       h["path"], h["line"], h["id"], h["type"], h["title"]))
        output.say(fmt("  {}", h["excerpt"].strip()), style="dim")
    output.say(summary)


def _cmd_sweep(args) -> int:
    """Run every active/challenged scar's violation regex over the tracked tree
    as it stands (#326). Read-only: writes no firing-log row, because a sweep is
    not an edit. Reports and exits 0; --exit-code turns a hit into exit 1."""
    store = _require_store(args)
    if store is None:
        return 1
    ctx = _repo_context(store)
    if ctx is None:
        return _refuse(args, "sweep needs a git repository (git ls-files failed)")
    firing = store.firing()
    swept = skipped = 0
    armed_ids: set[int] = set()
    found: list[dict] = []
    for rel in ctx.tracked_paths:
        content = ctx.file_contents.get(rel)
        if content is None:
            skipped += 1
            continue
        swept += 1
        for scar, rel_source in _armed_candidates(firing, store.root, rel):
            armed_ids.add(scar.id)
            for line_no, excerpt in _violation_lines(scar.violation, content):
                found.append({"id": scar.id, "type": scar.type,
                              "severity": scar.severity, "title": scar.title,
                              "source": str(rel_source), "path": rel,
                              "line": line_no, "excerpt": excerpt})
    found.sort(key=lambda h: (h["id"] is None, h["id"] or 0, h["path"], h["line"]))
    data = {"files": swept, "skipped": skipped, "scars": len(armed_ids),
            "hits": found}
    summary = (f"swept {swept} files, skipped {skipped}, "
               f"{len(armed_ids)} scars armed, {len(found)} hits")

    def plain():
        for h in found:
            output.say(output.fmt(
                "{}:{}: scar #{} ({}): {}",
                h['path'], h['line'], h['id'], h['type'], h['title']))
            output.say(output.fmt("  {}", h["excerpt"].strip()))
        output.say(summary)

    output.render(data=data, tty=lambda: _sweep_rich(found, summary), plain=plain)
    if getattr(args, "exit_code", False) and found:
        return 1
    return 0


def _cmd_challenge(args) -> int:
    return _cmd_transition(args, "challenged")


def _cmd_archive(args) -> int:
    if not str(args.id).isdigit():
        return _archive_candidate(args)
    args.id = int(args.id)
    return _cmd_transition(args, "archived")


def _archive_candidate(args) -> int:
    """Archive a candidate in place (#377): the file keeps its name and sits
    in candidates/ with status archived, so history stays and promote refuses
    it. The date and reason land in an evidence note."""
    store = _require_store(args)
    if store is None:
        return 1
    path, err = _resolve_candidate(store, args.id)
    if path is None:
        output.say(err)
        return 1
    try:
        store.archive_candidate(path, reason=args.reason, date=clock.today(),
                                actor=_resolve_actor(store, getattr(args, "reviewer", "")))
    except ValueError as exc:
        output.say(str(exc))
        return 1
    output.say(output.fmt(
        "archived -> {} (candidate kept in place; scar promote will refuse "
        "it)",
        path.name))
    return 0


def _cmd_reactivate(args) -> int:
    """Return a challenged or orphaned scar to active (#442); the lifecycle
    table decides which statuses may. An orphaned scar is refused while every
    anchor is still dead, judged as orphan detection judges it, since the next
    `scar orphan` would report it again at once. A scar whose act needs a new
    signature is told so: `scar resign` signs it, as for any active scar."""
    store = _require_store(args)
    if store is None:
        return 1
    found = next(((f, s) for f, s in store.parsed() if s.id == args.id), None)
    if found is not None and found[1].status == "orphaned":
        ctx = _repo_context(store)
        if ctx is None:
            output.say(output.fmt(
                "reactivate: git unavailable (not a repository?), so the anchors of "
                "orphaned scar #{} cannot be checked; nothing was changed",
                args.id))
            return 1
        if still_orphaned(store, ctx, *found):
            output.say(output.fmt(
                "every anchor of scar #{} is still dead, so orphan detection would "
                "report it again at once; nothing was changed. Fix its anchors "
                "first, or retire it: scar archive {} --reason ...",
                args.id, args.id))
            return 1
    return _cmd_transition(args, "active")


_TRANSITION_OUTCOME = {
    "challenged": ("still fires, marked as disputed; resolve it with "
                   "scar reactivate {id} --reason ... or scar archive {id} --reason ..."),
    "archived": "never fires again; history kept (scar why still shows it)",
    "active": "fires again",
}


def _act_followup(store: ScarStore, path: Path) -> list[str]:
    """The act errors lint reports for the scar at `path` as it now stands,
    each naming its remedy, so a status change says what it left to do. An
    unreadable config is left to lint, which reports it."""
    try:
        cfg = config.load(store.scars_dir)
    except config.ConfigError:
        return []
    from .lint import downgrade_findings
    rel = str(path.relative_to(store.root))
    return [finding.message for where, finding in
            downgrade_findings([(rel, read_scar(path))], cfg, store.next_id())
            if where == rel]


def _cmd_transition(args, new_status: str) -> int:
    store = _require_store(args)
    if store is None:
        return 1
    try:
        path = store.transition(args.id, new_status, reason=args.reason,
                                date=clock.today(),
                                actor=_resolve_actor(store, getattr(args, "reviewer", "")))
    except ValueError as exc:
        output.say(str(exc))
        return 1
    outcome = _TRANSITION_OUTCOME[new_status].format(id=args.id)
    output.say(output.fmt("{} -> {} ({})", new_status, path.relative_to(store.root), outcome))
    for message in _act_followup(store, path):
        output.say(output.fmt("lint will report: {}", message))
    return 0


@dataclass(frozen=True)
class _SignTarget:
    """One signed scar a rewriting tool wants to sign in place (#434): the scar
    as it stands (for its status), its file, the text judged when the plan was
    made and the text it is to become, built in memory and not yet written."""
    scar: object
    path: Path
    original: str
    new_text: str


def _not_signed_reason(scar_id, exc: signedpromote.SignedPromoteError) -> str:
    """Why a signed scar was left as it was when nothing had been asked of the
    person: the cause, and that no touch was requested."""
    return (f"scar #{scar_id} is signed and was not signed in place, no touch "
            f"was requested: {exc}")


def _sign_in_place(store: ScarStore, targets: list[_SignTarget]):
    """Sign each of `targets` in place, in the order given, and write each
    once, last. Returns (signed ids, refused as (id, reason, touch_spent)).
    The sequence itself belongs to signedpromote; this only orders it. Every
    refusal that needs no person is made before the first touch: the config,
    each scar's status, the machine checks, then the render check of every new
    record. A cancelled touch ends the asking: that scar and each one after it
    are refused. Any other failure refuses that scar and the run goes on."""
    signed: list = []
    refused: list = []
    try:
        org = signedpromote.signing_org(store)
    except signedpromote.SignedPromoteError as exc:
        return signed, [(t.scar.id, _not_signed_reason(t.scar.id, exc), False)
                        for t in targets]
    ready = []
    for t in targets:
        try:
            signedpromote.check_signable_status(t.scar)
        except signedpromote.SignedPromoteError as exc:
            refused.append((t.scar.id, _not_signed_reason(t.scar.id, exc), False))
        else:
            ready.append(t)
    if not ready:
        return signed, refused
    try:
        head = signedpromote.machine_checks(store, org, ready[0].scar.id)
    except signedpromote.SignedPromoteError as exc:
        return signed, refused + [(t.scar.id, _not_signed_reason(t.scar.id, exc), False)
                                  for t in ready]
    checked = []
    for t in ready:
        try:
            signedpromote.new_record_checks(store, org, t.path, t.new_text, head)
        except signedpromote.SignedPromoteError as exc:
            refused.append((t.scar.id, _not_signed_reason(t.scar.id, exc), False))
        else:
            checked.append(t)
    asking = True
    for t in checked:
        if not asking:
            refused.append((t.scar.id, f"scar #{t.scar.id} was not attempted: an earlier "
                            "touch was cancelled, so nothing more was asked", False))
            continue
        try:
            signedpromote.resign_one(store, org, t.path, t.original, t.new_text)
        except signedpromote.SignedPromoteError as exc:
            refused.append((t.scar.id, str(exc), exc.touch_spent))
            asking = not exc.cancelled
        else:
            signed.append(t.scar.id)
    return signed, refused


_ORPHAN_FIX_STYLES = (("no orphan-detected", "green"), ("not fixed", "yellow"),
                      ("fixed", "green"), ("refused", "red"))


def _orphan_fix_report(data: dict) -> _Report:
    """The lines `scar orphan --fix-renames` reports, from its data. Plain and
    terminal both read this list, so a line cannot reach one and miss the
    other (#429)."""
    fixed, skipped, refused = data["fixed"], data["skipped"], data["refused"]
    lines = []
    for f in fixed:
        label = "fixed (signed)" if f["signed"] else "fixed"
        lines += [f"{label} [#{f['scar_id']}] renamed anchor {old} -> {new}"
                  for old, new in f["renamed"].items()]
    lines += [f"not fixed [#{k['scar_id']}] no unambiguous, currently-tracked "
              "rename target \u2014 anchor left as-is" for k in skipped]
    lines += [f"refused [#{r['scar_id']}] {r['reason']}" for r in refused]
    if not fixed and not skipped and not refused:
        lines.append("no orphan-detected scars with a dead path anchor to fix")
    refused_note = f", {len(refused)} refused" if refused else ""
    lines.append(f"{len(fixed)} scar(s) fixed, {len(skipped)} left unfixed{refused_note}")
    return _Report(before=tuple(lines))


def _orphan_fix_plain(data: dict) -> None:
    for line in _orphan_fix_report(data).plain_lines():
        output.say(line)


def _orphan_fix_rich(data: dict) -> None:
    for line in _orphan_fix_report(data).before:
        output.say(_styled_line(line, _ORPHAN_FIX_STYLES))


def _orphan_fix_renames(store: ScarStore, findings, args) -> int:
    """`scar orphan --fix-renames`: surgically rewrite the anchor line for
    every dead path anchor that resolved to an unambiguous, currently-tracked
    git rename target (#109). Read-only stays the default; this is explicit
    opt-in and touches ONLY orphan-detected scars, never partial-rot (the
    fix there is re-anchoring, same posture as everywhere else partial-rot is
    handled).

    Each anchor rewrite is a single-line text replace, never a rebuild of the
    line from a parse (landmine #4), and each one appends a dated
    `fix-renames ... (git -M)` evidence note in the same write (#311), so the
    scar says its anchor was moved and that git, not a guess, claimed the move.

    A scar whose act matches its record is signed (#434): its new text is built
    in memory, shown to the person and written once with a new act. Unsigned
    scars are fixed first with no touch, so a cancelled touch never costs
    their fixes; the signed ones follow in id order.
    """
    id_to_path = {s.id: f for f, s in store.parsed() if s.id is not None}
    id_to_scar = {s.id: s for _f, s in store.parsed() if s.id is not None}
    fixed: list[tuple[int | None, dict[str, str], bool]] = []
    skipped: list[int | None] = []
    # Refused: by the write gate (#412), or because a signed scar could not be
    # signed in place (#434). Reported per scar; the batch carries on.
    refused: list[tuple[int | None, str, bool]] = []
    signed_targets: dict[int, _SignTarget] = {}
    renamed_of: dict[int, dict[str, str]] = {}
    fix_date = clock.today()
    actor = _resolve_actor(store, getattr(args, "reviewer", ""))
    for of in findings:
        path = id_to_path.get(of.scar_id)
        if not of.renamed or path is None:
            if of.dead_path_anchors:
                skipped.append(of.scar_id)
            continue
        scar = id_to_scar[of.scar_id]
        if signedpromote.is_signed(scar):
            original = read_scar_text(path, keep_newlines=True)
            try:
                new_text = anchor_rewrites_text(
                    original, rename_rewrites(of.renamed, fix_date), actor)
            except UnreadableValue as exc:
                refused.append((of.scar_id, str(exc), False))
                continue
            if new_text == original:
                skipped.append(of.scar_id)
            else:
                signed_targets[of.scar_id] = _SignTarget(scar, path, original, new_text)
                renamed_of[of.scar_id] = of.renamed
            continue
        try:
            changed = apply_rename_fix(path, of.renamed, fix_date, actor)
        except (SignedRecordWouldChange, UnreadableValue) as exc:
            refused.append((of.scar_id, str(exc), False))
            continue
        if changed:
            fixed.append((of.scar_id, of.renamed, False))
        else:
            skipped.append(of.scar_id)
    ordered = [signed_targets[sid] for sid in sorted(signed_targets)]
    signed_ids, signed_refused = _sign_in_place(store, ordered) if ordered else ([], [])
    fixed += [(sid, renamed_of[sid], True) for sid in signed_ids]
    refused += signed_refused

    data = {
        "fixed": [{"scar_id": sid, "renamed": renamed, "signed": is_signed}
                  for sid, renamed, is_signed in fixed],
        "skipped": [{"scar_id": sid} for sid in skipped],
        "refused": [{"scar_id": sid, "reason": reason, "touch_spent": spent}
                    for sid, reason, spent in refused],
    }
    output.render(data=data, tty=lambda: _orphan_fix_rich(data), plain=lambda: _orphan_fix_plain(data))
    # A batch with a refusal is not a clean success: a human has work to do.
    return 1 if refused else 0


def _cmd_orphan(args) -> int:
    """List firing scars whose every anchor is dead. Read-only by default;
    --apply persists status: orphaned via store.transition(), recording the
    actor; --fix-renames rewrites dead-but-renamed anchor lines (also opt-in,
    also recording the actor, #109). Neither is gated on a person: only a
    signed scar needs a presence touch, and CI is simply not given the flag."""
    store = _require_store(args)
    if store is None:
        return 1
    ctx = _repo_context(store)
    if ctx is None:
        # Orphan detection is the whole job here; without git we cannot know the
        # tracked set. Surface it rather than report a spurious all-orphaned tree.
        return _refuse(args, "orphan: git unavailable (not a repository?) \u2014 cannot "
                             "determine tracked files; orphan detection skipped")
    findings = detect_orphans(store, ctx, repo=store.root)

    if getattr(args, "fix_renames", False):
        return _orphan_fix_renames(store, findings, args)

    if not args.apply:
        partial = detect_partial_rot(store, ctx, repo=store.root)
        data = {
            "orphan_detected": [{"scar_id": of.scar_id, "file": of.file,
                                 "reason": _orphan_reason(of)} for of in findings],
            "partial_rot": [{"scar_id": pr.scar_id, "file": pr.file,
                             "reason": _partial_rot_reason(pr)} for pr in partial],
        }

        def plain():
            if not findings:
                output.say("no orphan-detected scars")
            else:
                for of in findings:
                    output.say(output.fmt("orphan-detected {} {}",
                                          output.ref(of.scar_id, of.file), _orphan_reason(of)))
                output.say(output.fmt(
                    "{} orphan(s) detected, review, then `scar orphan --apply --id N "
                    "--reason ...` to persist",
                    len(findings)))
            # Partial rot is advisory and surfaced separately, never persisted as
            # orphaned (the fix is re-anchoring, not a status transition). #35.
            for pr in partial:
                output.say(output.fmt("partial-rot {} {}",
                                      output.ref(pr.scar_id, pr.file), _partial_rot_reason(pr)))
            if partial:
                output.say(output.fmt(
                    "{} partial-rot, advisory; re-anchor the dead anchor(s). Not an "
                    "orphan (still firing on survivors).",
                    len(partial)))

        output.render(data=data, tty=lambda: _orphan_rich(findings, partial), plain=plain)
        return 0

    # --apply: persist. Records the actor; never wire into CI/lint (advisory).
    if args.id is None:
        return _refuse(args, "--apply requires --id N (persist one reviewed orphan at a time)")
    target = next((of for of in findings if of.scar_id == args.id), None)
    if target is None:
        ids = ", ".join(str(of.scar_id) for of in findings) or "(none)"
        return _refuse(args, f"scar #{args.id} is not orphan-detected; detected ids: {ids}")
    note = f"{args.reason} [orphan: {_orphan_reason(target)}]"
    try:
        path = store.transition(args.id, "orphaned", reason=note, date=clock.today(),
                                actor=_resolve_actor(store, getattr(args, "reviewer", "")))
    except ValueError as exc:
        return _refuse(args, str(exc))
    rel = path.relative_to(store.root)
    data = {"orphaned": True, "scar_id": args.id, "path": str(rel), "reason": note}

    def plain():
        output.say(output.fmt(
            "orphaned -> {} (never fires again; history kept, "
            "anchors-live-again hint will surface if the code returns)",
            rel))

    output.render(data=data, tty=plain, plain=plain)
    return 0


# ---------------------------------------------------------------------------
# scar reanchor (#111), orphan recovery v1: propose new anchors for
# orphaned/partial-rot scars. Consumes BOTH detect_orphans and
# detect_partial_rot findings for the path side, plus its own symbol-liveness
# scan (orphan.py never tracked symbol anchors, #90 stdlib-only core), plus
# a diagnostic-only surface for dead pattern anchors (never an applyable
# proposal, regenerating a regex is a v1 cut, #54 discipline).
# ---------------------------------------------------------------------------

def _pattern_diagnostic(repo: Path, scar_id: int | None, pattern: str) -> dict:
    """One dead pattern anchor's diagnostic line: 'last matched at <sha7>'
    from a single bounded `git log -G -n 1`, or a skip note. Never an
    applyable proposal, pattern regeneration is an explicit v1 cut.

    Landmine #6 (single-escape / ReDoS anchors): reuse lint's own
    `_is_redos_prone` guard before ever handing a user-authored pattern to
    git's `-G` regex engine, a pathological pattern must never run, even in
    a read-only diagnostic.
    """
    if _is_redos_prone(pattern):
        return {"scar_id": scar_id, "dead_anchor": pattern,
                "diagnostic": "skipped, pathological pattern (ReDoS risk)"}
    try:
        proc = _git(repo, "log", "-G", pattern, "-n", "1", "--format=%H")
    except OSError:
        return {"scar_id": scar_id, "dead_anchor": pattern, "diagnostic": "no prior match found"}
    sha = proc.stdout.strip() if proc.returncode == 0 else ""
    if not sha:
        return {"scar_id": scar_id, "dead_anchor": pattern, "diagnostic": "no prior match found"}
    return {"scar_id": scar_id, "dead_anchor": pattern, "diagnostic": f"last matched at {sha[:7]}"}


def _reanchor_collect(store: ScarStore, ctx, repo: Path):
    """Every reanchor proposal + pattern diagnostic across the repo.
    Read-only. Path proposals skip any dead anchor #109's rename-follower
    already resolved (`finding.renamed`), reanchor is the residue rename-
    following doesn't cover, not a second opinion on the same anchor."""
    tracked = set(ctx.tracked_paths)
    orphans = detect_orphans(store, ctx, repo=repo)
    partial = detect_partial_rot(store, ctx, repo=repo)

    proposals = []
    pattern_diag = []
    for finding in (*orphans, *partial):
        for anchor in finding.dead_path_anchors:
            if anchor in finding.renamed:
                continue  # already solved by git rename-following (#109)
            proposals.extend(propose_path_reanchors(repo, finding.scar_id, anchor, tracked))
        for pattern in finding.dead_pattern_anchors:
            pattern_diag.append(_pattern_diagnostic(repo, finding.scar_id, pattern))

    for _f, scar in store.firing():
        proposals.extend(propose_symbol_reanchors_for_scar(repo, scar, tracked))

    return proposals, pattern_diag


def _reanchor_data(proposals, pattern_diag) -> dict:
    return {
        "proposals": [
            {"scar_id": p.scar_id, "anchor_kind": p.anchor_kind, "dead_anchor": p.dead_anchor,
             "proposed_anchor": p.proposed_anchor, "confidence": p.confidence,
             "signal": p.signal, "evidence": p.evidence}
            for p in proposals
        ],
        "pattern_diagnostics": pattern_diag,
    }


def _reanchor_report(data: dict) -> _Report:
    """The lines `scar reanchor` reports in list mode, from its data (#429).
    Proposals come first, one line each and in order, then the pattern
    diagnostics, then the footer."""
    proposals, diags = data["proposals"], data["pattern_diagnostics"]
    if not proposals and not diags:
        return _Report(before=("no reanchor proposals",))
    lines = [f"reanchor [#{p['scar_id']}] {p['anchor_kind']} {p['dead_anchor']} -> "
             f"{p['proposed_anchor']} ({p['confidence']}, signal {p['signal']}) "
             f"\u2014 {p['evidence']}" for p in proposals]
    lines += [f"pattern [#{d['scar_id']}] {d['dead_anchor']}: {d['diagnostic']} "
              "(diagnostic only \u2014 never auto-applied)" for d in diags]
    lines.append(f"{len(proposals)} proposal(s), {len(diags)} pattern diagnostic(s) "
                 "\u2014 review, then `scar reanchor --apply --id N` to persist")
    return _Report(before=tuple(lines))


def _reanchor_plain(data: dict) -> None:
    for line in _reanchor_report(data).plain_lines():
        output.say(line)


def _reanchor_rich(data: dict) -> None:
    lines = _reanchor_report(data).before
    proposals = data["proposals"]
    for i, line in enumerate(lines):
        if not proposals and not data["pattern_diagnostics"]:
            output.say(output.styled("green", line))
        elif i < len(proposals):
            # The first len(proposals) lines are the proposals, in order.
            style = "green" if proposals[i]["confidence"] == "high" else "yellow"
            output.say(_styled_line(line, (("reanchor", style),)))
        else:
            output.say(_styled_line(line, (("pattern", "dim"),)))


def _reanchor_apply_report(data: dict, scar_id: int) -> _Report:
    """The lines `scar reanchor --apply` reports, from its data (#429)."""
    fixed, skipped = data["fixed"], data["skipped"]
    lines = [f"{'fixed (signed)' if f['signed'] else 'fixed'} [#{scar_id}] "
             f"{f['anchor_kind']} {f['dead_anchor']} -> {f['proposed_anchor']}"
             for f in fixed]
    lines += [f"not fixed [#{scar_id}] {k['anchor_kind']} {k['dead_anchor']}: {k['reason']}"
              for k in skipped]
    lines += [f"refused [#{scar_id}] {r['reason']}" for r in data["refused"]]
    lines.append(f"{len(fixed)} anchor(s) fixed, {len(skipped)} left unfixed \u2014 status "
                 "unchanged (anchors-live-again hint will surface on next `scar lint`)")
    return _Report(before=tuple(lines))


_REANCHOR_APPLY_STYLES = (("not fixed", "yellow"), ("fixed", "green"), ("refused", "red"))


def _reanchor_apply_plain(data: dict, scar_id: int) -> None:
    for line in _reanchor_apply_report(data, scar_id).plain_lines():
        output.say(line)


def _reanchor_apply_rich(data: dict, scar_id: int) -> None:
    for line in _reanchor_apply_report(data, scar_id).before:
        output.say(_styled_line(line, _REANCHOR_APPLY_STYLES))


def _reanchor_apply(store: ScarStore, ctx, repo: Path, args) -> int:
    """`scar reanchor --apply --id N`: rewrite ONLY the dead anchors on scar
    #N that have exactly one high-confidence candidate (target is already
    guaranteed tracked, every proposal's candidate comes from the tracked
    set). A dead anchor with zero candidates, or two-or-more (any tier,
    ambiguity is the signal itself), is reported but left untouched: partial
    re-anchoring on a multi-anchor scar is expected, not an error. Never
    flips status: the anchors-live-again hint on the next `scar lint` is how
    a human notices and reactivates (same posture as #109's --fix-renames)."""
    tracked = set(ctx.tracked_paths)
    id_to_path = {s.id: f for f, s in store.parsed() if s.id is not None}
    id_to_scar = {s.id: s for _f, s in store.parsed() if s.id is not None}
    scar_file = id_to_path.get(args.id)
    scar = id_to_scar.get(args.id)

    orphans = detect_orphans(store, ctx, repo=repo)
    partial = detect_partial_rot(store, ctx, repo=repo)
    finding = next((f for f in (*orphans, *partial) if f.scar_id == args.id), None)

    dead_anchors: list[tuple[str, str]] = []
    if finding is not None:
        for anchor in finding.dead_path_anchors:
            if anchor not in finding.renamed:  # #109 already solved this one
                dead_anchors.append(("path", anchor))
    if scar is not None:
        for anchor in dead_symbol_anchors(scar, repo, tracked):
            dead_anchors.append(("symbol", anchor))

    if scar_file is None or not dead_anchors:
        return _refuse(args, f"scar #{args.id} has no reanchor proposals")

    proposals, _pattern_diag = _reanchor_collect(store, ctx, repo)
    groups: dict[tuple[str, str], list] = {}
    for p in proposals:
        if p.scar_id == args.id:
            groups.setdefault((p.anchor_kind, p.dead_anchor), []).append(p)

    fixed: list[tuple[str, str, str]] = []
    skipped: list[tuple[str, str, str]] = []
    # Each rewrite carries its note (#296, #311), formatted before the file is
    # touched so the confidence tier is read off the proposal, not re-derived.
    rewrites: list[tuple[str, str, str, str]] = []
    apply_date = clock.today()
    actor = _resolve_actor(store, getattr(args, "reviewer", ""))
    for kind, dead in dead_anchors:
        plist = groups.get((kind, dead), [])
        if not plist:
            skipped.append((kind, dead, "no candidate found"))
            continue
        if len(plist) > 1:
            skipped.append((kind, dead, f"ambiguous, {len(plist)} candidates"))
            continue
        only = plist[0]
        if only.confidence != "high":
            skipped.append((kind, dead, "low confidence, needs human review"))
            continue
        fixed.append((kind, dead, only.proposed_anchor))
        rewrites.append((kind, dead, only.proposed_anchor, format_reanchor_note(
            apply_date, kind, dead, only.proposed_anchor, only.confidence)))

    # A scar whose act matches its record is signed (#434): its new text, anchors
    # then notes, is built in memory, shown to the person and written once with a
    # new act. An unsigned scar is written as it always was. Either way a refusal
    # happens before the first byte is written, so no anchor change and no note
    # is left behind.
    refusal: str | None = None
    touch_spent = False
    signed = False
    if fixed and signedpromote.is_signed(scar):
        original = read_scar_text(scar_file, keep_newlines=True)
        try:
            new_text = anchor_rewrites_text(original, rewrites, actor)
        except UnreadableValue as exc:
            refusal, fixed = str(exc), []
        else:
            signed_ids, signed_refused = _sign_in_place(
                store, [_SignTarget(scar, scar_file, original, new_text)])
            signed = bool(signed_ids)
            if signed_refused:
                (_sid, refusal, touch_spent), = signed_refused
                fixed = []
    else:
        try:
            # Anchors and their notes in one write, the same text the signed
            # branch builds, so no anchor change ever lands without its note.
            apply_anchor_rewrites(scar_file, rewrites, actor)
        except (SignedRecordWouldChange, UnreadableValue) as exc:
            refusal = str(exc)
            fixed = []

    data = {
        "fixed": [{"anchor_kind": k, "dead_anchor": d, "proposed_anchor": n, "signed": signed}
                  for k, d, n in fixed],
        "skipped": [{"anchor_kind": k, "dead_anchor": d, "reason": r} for k, d, r in skipped],
        "refused": ([{"scar_id": args.id, "reason": refusal, "touch_spent": touch_spent}]
                    if refusal else []),
    }

    output.render(data=data, tty=lambda: _reanchor_apply_rich(data, args.id),
                  plain=lambda: _reanchor_apply_plain(data, args.id))
    return 1 if refusal else 0


def _cmd_reanchor(args) -> int:
    """List (default) or apply (--apply --id N) reanchor proposals for
    orphaned/partial-rot scars, orphan recovery v1 (#111). Read-only by
    default; --apply records the actor, rewrites one reviewed scar at a time, and never
    touches status (same posture as `orphan --fix-renames`)."""
    store = _require_store(args)
    if store is None:
        return 1
    ctx = _repo_context(store)
    if ctx is None:
        return _refuse(args, "reanchor: git unavailable (not a repository?) \u2014 cannot "
                             "trace anchors; reanchor skipped")

    if args.apply:
        if args.id is None:
            return _refuse(args, "--apply requires --id N (persist one reviewed scar's "
                                 "eligible anchors at a time)")
        return _reanchor_apply(store, ctx, store.root, args)

    proposals, pattern_diag = _reanchor_collect(store, ctx, store.root)
    data = _reanchor_data(proposals, pattern_diag)
    output.render(data=data, tty=lambda: _reanchor_rich(data),
                  plain=lambda: _reanchor_plain(data))
    return 0


SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _cmd_brief(args) -> int:
    """Paste-ready scar block for sub-agent launch prompts (#176). Plain text
    only, on tty and non-tty alike, the output IS the machine artifact
    (scar #8: never rich on a machine path), so no rendering layer here."""
    store = _store_for(args)
    if store is None:
        print("no .scars/ directory found", file=sys.stderr)
        return 1
    outside = _outside_root(args, store, args.paths)
    if outside is not None:
        print(outside, file=sys.stderr)
        return 1
    paths = ([store.contain(p) for p in args.paths]
             if getattr(args, "root", None) is not None else args.paths)
    firing = store.firing()
    selected = []
    for source, scar in firing:
        if args.paths and not scar.command_anchors:
            # Overlap in either direction: anchor covers the path, or the
            # given path (a directory) covers the anchor. Pattern anchors
            # are tested against the path string, mirroring injection.
            from .match import _path_anchor_overlaps, _pattern_anchor_matches
            hit = any(_path_anchor_overlaps(a, p)
                      for a in scar.path_anchors for p in paths)
            if not hit:
                hit = any(_pattern_anchor_matches(pat, p)
                          for pat in scar.pattern_anchors for p in paths)
            if not hit:
                continue
        selected.append(scar)
    selected.sort(key=lambda s: (SEVERITY_ORDER.get(s.severity, 2),
                                 -s.confidence, s.id or 0))
    if not selected:
        return 0
    header = (f"Repo negative knowledge ({len(selected)} scar(s)), do not "
              "repeat these recorded mistakes:")
    lines, omitted = [header], 0
    budget = max(args.max_chars - len(header), 0)
    for scar in selected:
        sid = f"#{scar.id}" if scar.id is not None else "cand"
        entry = (f"- [{scar.type} {sid} | {scar.severity}] {scar.title}"
                 f", {rule_line(scar.body)}")
        if len(entry) + 1 > budget:
            omitted += 1
            continue
        budget -= len(entry) + 1
        lines.append(entry)
    if omitted:
        lines.append(f"(+{omitted} more scar(s) omitted by --max-chars, "
                     "run `scar status` for the full set)")
    output.machine("\n".join(lines))
    return 0


def _cmd_why(args) -> int:
    """History of pain for a path: every scar that anchors it, any status."""
    store = _require_store(args)
    if store is None:
        return 1
    outside = _outside_root(args, store, [args.path])
    if outside is not None:
        return _refuse(args, outside)
    rel = (store.contain(args.path) if getattr(args, "root", None) is not None
           else str(Path(args.path).resolve().relative_to(store.root)))
    records = store.scars_for_path(rel)
    data = {
        "path": rel,
        "records": [{"status": s.status, "type": s.type, "id": s.id, "title": s.title,
                     "file": f.name, "body": s.body[:300]} for f, s in records],
    }

    def plain():
        for f, s in records:
            output.say(output.fmt("{} {}  ({})", output.bracketed(f"{s.status} {s.type} #{s.id}"),
                                  s.title, f.name))
            output.say(output.fmt("  {}\n", s.body[:300].replace("\n", "\n  ")))
        if not records:
            output.say(output.fmt("no recorded pain for {}", rel))

    output.render(data=data, tty=lambda: _why_rich(rel, records), plain=plain)
    return 0


def _read_firing_log(log_path: Path, *,
                     duplicates: dict[tuple, list[dict]] | None = None,
                     deliveries: list[dict] | None = None,
                     rolled: Rolled | None = None) -> list[dict]:
    """Read the machine-global firing log, deduplicated for reporting.

    Line-shape defence (landmine #12: blanket per-line guard, keep only dicts,
    distrust slice math) lives in firing_log, which hooks calls too. Do not
    re-add a local copy here; two copies drifting is what the landmine records.
    `rolled`, when given, receives the counts gc kept, from the same read (#544).

    Rows describing the same tool call are collapsed (#250), see firing_log.call_identity.
    Stats can keep the other deliveries for origin reconciliation. The first
    row still determines the time window and every existing metric. Holdout
    needs the original order because its identity includes the session and
    excludes changes to the length of a reminder.
    """
    records, rollup_lines = read_firing_log_and_rollups(log_path)
    rolled = Rolled() if rolled is None else rolled
    rolled.load(rollup_lines)
    return collapse(records, rolled.seen, duplicates=duplicates, deliveries=deliveries)


def _parse_window_bound(text: str, *, end_of_day: bool):
    """Parse an ISO date or datetime for --since/--until. None if unparseable.

    A BARE DATE is asymmetric on purpose: as --since it means 00:00:00 that
    day, as --until it means the end of that day. `--since D --until D` is
    therefore the whole of day D, which is what someone naming two dates means.
    An explicit time is used verbatim in both directions.
    """
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(text.strip())
    except Exception:
        return None
    if end_of_day and len(text.strip()) == 10:  # 'YYYY-MM-DD', no time given
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    return dt


def _filter_window(records: list[dict], lo, hi) -> tuple[list[dict], int]:
    """Keep records whose `ts` falls within [lo, hi]; both bounds optional.

    Returns (kept, excluded_undated). A record whose `ts` is missing, not a
    string, unparseable, or not comparable to the bounds (naive vs aware) is
    EXCLUDED and counted, never silently kept, and never silently dropped
    either: the caller reports the count so a window states what it could not
    place. Per landmine #12 every line is guarded blanket-style, because the
    log is written best-effort and any shape can appear.
    """
    from datetime import datetime
    if lo is None and hi is None:
        return records, 0
    kept, undated = [], 0
    for rec in records:
        ts = rec.get("ts")
        dt = None
        if isinstance(ts, str):
            try:
                dt = datetime.fromisoformat(ts)
            except Exception:
                dt = None
        if dt is None:
            undated += 1
            continue
        try:
            if (lo is not None and dt < lo) or (hi is not None and dt > hi):
                continue
        except Exception:
            undated += 1  # naive vs aware, or anything else uncomparable
            continue
        kept.append(rec)
    return kept, undated


class _OrderedKeySet(frozenset):
    """A frozenset whose iteration follows its definition tuple (#552)."""

    _order: tuple[str, ...]

    def __new__(cls, keys: tuple[str, ...]) -> _OrderedKeySet:
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key in _OrderedKeySet")
        self = super().__new__(cls, keys)
        self._order = keys
        return self

    def __iter__(self):
        return iter(self._order)


# The measurement stages (#214). ONE definition, so a new stage or a new
# surface cannot silently reach only some of them, that has now happened
# twice (#225 Rich, #227 --all-repos). tests/test_cli.py asserts every stats
# surface exposes exactly these keys. Ordered as documented in SPEC.md (§9)
# so `scar stats --json` is byte-identical across PYTHONHASHSEED runs (#552).
STAGE_KEYS = _OrderedKeySet((
    "demotions",
    "demotions_path_only",
    "demotions_cooldown",
    "demotions_reason_unknown",
    "census_known",
    "census_unknown",
    "cofires_per_edit",
    "edits_multi_fire",
    "path_only_ratio",
    "edits_observed",
    "injection_rate",
    "retrieval_misses",
    "armed_firings",
    "armed_unknown",
    "violation_evidence_summarized",
    "violation_evidence_unknown",
    "firings_block_capable",
    "firings_advisory",
    "firings_block_unknown",
    "all_firings_advisory",
    "firings_context_known",
    "firings_context_unknown",
    "command_firings",
    "firings_kind_unknown",
))


def _stage_block(agg: dict) -> dict:
    """The stage fields for one aggregated repo, keyed by STAGE_KEYS."""
    return {k: agg[k] for k in STAGE_KEYS}


# Instrument health (#237). Separate from STAGE_KEYS on purpose: the stages
# are measurements, these say whether the measurements can be believed at
# all. Same parity discipline, one definition, every surface.
HEALTH_KEYS = _OrderedKeySet((
    "instrument_disconnected",
    "posttool_silent",
    "last_fired_age_days",
    "verdicts_expected",
    "verdicts_observed",
    "verdicts_unresolved",
    "verdicts_unplaceable",
))


def _health_block(agg: dict) -> dict:
    """The health fields for one aggregated repo, keyed by HEALTH_KEYS."""
    return {k: agg[k] for k in HEALTH_KEYS}


# How a repository set pools each stage and health key (#568, SPEC 9.19). Every
# key is in exactly one group, and tests fail when a new one is not.
# ANY_KEYS are alarms: one repo is enough, because recomputing them from sums
# would let a healthy repo hide a broken one.
ANY_KEYS = frozenset({"instrument_disconnected", "posttool_silent"})
# Never added or averaged: rebuilt from summed parts (_stage_ratios), refused
# when any repo refused (retrieval_misses), or taken from the newest firing.
RECOMPUTED_KEYS = frozenset({"retrieval_misses", "cofires_per_edit",
                             "path_only_ratio", "injection_rate",
                             "all_firings_advisory", "last_fired_age_days"})
SUMMED_KEYS = (STAGE_KEYS | HEALTH_KEYS) - ANY_KEYS - RECOMPUTED_KEYS


def _stage_ratios(counts: dict, parts: dict, *, zero_hits_logged: bool) -> dict:
    """The figures derived from counts, for one repo and for a pooled set, so
    a rate is always computed from sums and never averaged (scar 29).

    A ratio with no denominator is refused, not zeroed (#286). An injection
    rate is only defensible once zero-hit passes are logged: without them the
    log holds ONLY edits that matched, so firings/edits is 100% by
    construction (#217). "Entirely advisory" is a universal claim, so one row
    of unknown capability is enough to make it unsayable (#278)."""
    known, total = counts["census_known"], parts["census_total"]
    edits = counts["edits_observed"]
    return {
        "cofires_per_edit": total / known if known else None,
        "path_only_ratio": parts["census_path_only"] / total if total else None,
        "injection_rate": (round(parts["injected_edits"] / edits, 3)
                           if zero_hits_logged and edits else None),
        "all_firings_advisory": (counts["firings_advisory"] > 0
                                 and counts["firings_block_capable"] == 0
                                 and counts["firings_block_unknown"] == 0),
    }


def _pool_stages(aggs: list[dict], last_fired: str | None) -> dict:
    """The stage and health fields for a set of repos, each aggregated on its
    own. Only counts cross repos here, never a scar id (#568)."""
    pooled = {k: sum(a[k] for a in aggs) for k in SUMMED_KEYS}
    pooled.update({k: any(a[k] for a in aggs) for k in ANY_KEYS})
    misses = [a["retrieval_misses"] for a in aggs]
    pooled["retrieval_misses"] = None if None in misses else sum(misses)
    parts = {k: sum(a["rate_parts"][k] for a in aggs)
             for k in ("injected_edits", "census_total", "census_path_only")}
    # One repo without zero-hit logging would add edits that all matched.
    logged = all(a["rate_parts"]["zero_hit_edits"] for a in aggs if a["edits_observed"])
    pooled.update(_stage_ratios(pooled, parts, zero_hits_logged=logged))
    pooled["last_fired_age_days"] = clock.age_in_days(last_fired)
    return {**_stage_block(pooled), **_health_block(pooled)}


INSTRUMENT_WARNING = (
    "WARNING: violations recorded but NO precheck records, the precheck hook "
    "is almost certainly not installed, so no scar can ever have fired. This "
    "is a broken install, not a measurement. Run `scar hook install`, then "
    "`scar hook status` to confirm all hooks are present."
)


POSTTOOL_SILENT_WARNING = (
    "WARNING: armed scars fired but NO posttool verdict was ever recorded, "
    "the posttool hook is almost certainly not installed, so a violation "
    "could not have been recorded even if one occurred. Zero violations in "
    "this window is a broken install, not compliance. Run `scar hook "
    "install`, then `scar hook status` to confirm all hooks are present."
)


def _health_lines(block: dict) -> list[str]:
    """Health lines, shared by every renderer. The firing age is REPORTED and
    never thresholded: a 'stale' cutoff would be an unvalidated fitted
    parameter, which this metric set has refused since #54/#95."""
    lines = []
    if block["instrument_disconnected"]:
        lines.append(INSTRUMENT_WARNING)
    # The mirror of the above (#277). The pre-#277 guard only observed the
    # precheck half dying; this one observes the posttool half dying, which is
    # the direction that FLATTERS the result and so is the more dangerous of
    # the two to leave unwatched.
    if block.get("posttool_silent"):
        lines.append(POSTTOOL_SILENT_WARNING)
    unresolved = block.get("verdicts_unresolved") or 0
    if unresolved and not block.get("posttool_silent"):
        lines.append(f"{unresolved} armed firing(s) have no posttool verdict, "
                     "unresolved, NOT clean")
    age = block["last_fired_age_days"]
    if age is not None:
        lines.append(f"newest firing: {age} day(s) old")
    return lines


def _observed_violations(compliance: dict) -> int:
    """Every violation observed in scope, joined to an armed firing or not."""
    return compliance["V"] + compliance["violations_unmatched"]


def _stage_lines(block: dict, violations: int, total_firings: int) -> list[str]:
    """The three stage lines, shared by every renderer so plain and Rich can
    never disagree about what a stage says."""
    rate = block.get("injection_rate")
    misses = block["retrieval_misses"]
    if misses is None:
        # Refused, not zero. Every violation in a disconnected window looks
        # like a retrieval miss by construction (#236), reporting the count
        # would publish an artifact of the broken install as a finding.
        retrieval = ("retrieval: SUPPRESSED, the instrument is disconnected, "
                     "so this window cannot measure retrieval")
    elif rate is not None:
        retrieval = (f"retrieval: {rate:.1%} of {block['edits_observed']} observed "
                     f"edit(s) injected a scar; {misses} missed firing(s)")
    else:
        retrieval = f"retrieval: {misses} missed firing(s), LOWER BOUND"
    # #294: what the retrieval line LEFT OUT. "of N observed edit(s)" is only
    # true because command firings and rows that predate `anchor_kind` are
    # excluded from N, and an exclusion nobody can see reads as an absence.
    commands = block.get("command_firings") or 0
    kind_unknown = block.get("firings_kind_unknown") or 0
    anchors = []
    if commands:
        anchors.append(f"{commands} command firing(s), not observed edits")
    if kind_unknown:
        anchors.append(f"{kind_unknown} row(s) of unknown anchor kind "
                       "(logged before it was recorded)")
    anchor_line = ("anchors: " + "; ".join(anchors)
                   + ", excluded from the edit denominators") if anchors else None
    # #266: the enforcement denominator that can actually fail. A firing on a
    # scar with no tripwire could never have been recorded as violated, so the
    # armed count is the honest denominator; `armed_unknown` names the rows
    # that predate the field rather than folding them into either side.
    armed = block.get("armed_firings")
    unknown = block.get("armed_unknown") or 0
    enforcement = f"enforcement: {violations} violation(s) / {total_firings} firing(s)"
    if armed is not None:
        enforcement += f"; {armed} on violation-armed scar(s)"
        # Read from per_scar, which gc keeps, so the wording survives a trim.
        if any(e["command_count"] for e in block.get("per_scar", ())):
            enforcement += ", command firings not counted"
        if unknown:
            enforcement += f", {unknown} unplaceable (logged before arming was recorded)"
    # #278: what the enforcement number is EVIDENCE of. Zero violations where
    # refusing an action was never possible is a different claim from zero
    # violations where it was, and the two are numerically identical.
    capable = block.get("firings_block_capable")
    advisory = block.get("firings_advisory") or 0
    cap_unknown = block.get("firings_block_unknown") or 0
    rolled = block.get("rollup", {}).get("firings") or 0
    in_log = f" of the {total_firings - rolled} still in the log" if rolled else ""
    if block.get("all_firings_advisory"):
        every = "every firing still in the log" if rolled else "every firing"
        enforcement += (f"; {every} was ADVISORY, nothing here could "
                        "refuse an action, so this measures what the agent "
                        "did, never what it was prevented from doing")
    elif capable:
        enforcement += (f"; {capable} firing(s) could refuse the action, "
                        f"{advisory} advisory{in_log}")
    if cap_unknown:
        enforcement += (f", {cap_unknown} of unknown capability (logged "
                        "before it was recorded)")
    evidence_summarized = block.get("violation_evidence_summarized", 0)
    evidence_unknown = block.get("violation_evidence_unknown", 0)
    if evidence_summarized or evidence_unknown:
        enforcement += (f"; evidence: {evidence_summarized} summarized (no raw text), "
                        f"{evidence_unknown} unknown (missing or invalid evidence); "
                        "summaries alone cannot adjudicate violations")
    # #284: what the demotions are EVIDENCE of. A path-only demotion is a
    # near-miss on the file, a cooldown demotion is a content hit we chose not
    # to repeat; one blended number hides which precision story this repo
    # is telling. Unknown rows are named, never folded into either side.
    demotions = f"demotions: {block['demotions']} scar(s) rendered as one-liners"
    path_only = block.get("demotions_path_only") or 0
    cooldown = block.get("demotions_cooldown") or 0
    reason_unknown = block.get("demotions_reason_unknown") or 0
    if path_only or cooldown:
        demotions += f"; {path_only} path-only, {cooldown} cooldown"
    if reason_unknown:
        demotions += (f"{',' if (path_only or cooldown) else ';'} {reason_unknown} "
                      "of unknown reason (logged before it was recorded)")
    # #286: co-fires per edit is the leading indicator for the compliance
    # cliff (two anchored lessons on one edit, pulling apart), and the
    # path-only share is a PROXY for the false-anchor rate, never the rate:
    # the true rate needs ground truth about applicability that nothing
    # here produces. Both are refused, not zeroed, when no row carries a
    # census, and rows without one are named rather than absorbed.
    known = block.get("census_known") or 0
    unknown_census = block.get("census_unknown") or 0
    per_edit = block.get("cofires_per_edit")
    ratio = block.get("path_only_ratio")
    if per_edit is None:
        cofires = "co-fires: UNKNOWN, no row carries a census yet"
    else:
        cofires = (f"co-fires: {per_edit:.1f} per edit over {known} row(s), "
                   f"{block.get('edits_multi_fire') or 0} edit(s) with 2+")
        if ratio is not None:
            cofires += (f"; path-only share {ratio:.1%} "
                        "(a proxy for false-anchor rate, not the rate)")
    if unknown_census:
        cofires += f"; {unknown_census} row(s) without a census (logged before it was recorded)"
    lines = [
        enforcement,
        retrieval,
    ]
    if anchor_line:
        lines.append(anchor_line)
    lines += [demotions, cofires]
    lines += _compliance_lines(block)
    if "rollup" in block:
        lines += _rollup_lines(block, total_firings)
    return lines


RETRIEVAL_FLOOR_NOTE = (
    "note: retrieval is a LOWER BOUND, not a rate, it counts only violations "
    "with no prior firing on that target. Misses on scars with no violation: "
    "pattern are not observable from this log."
)


# Mirrors hooks.VERDICT_EXPECTED_KEY. Imported lazily there, duplicated here
# as a module constant so the read path stays free of a hook import.
_VERDICT_EXPECTED_KEY = "verdict_expected"
_CONTEXT_BYTES_KEY = "context_bytes"


def _per_scar_entries(tally: Tally) -> list[dict]:
    """The per_scar list (#544), from the tallies `compliance` is pooled from.
    `violations` is None, never 0, when no firing of the scar was armed and
    could be judged (`can_be_judged`, #571)."""
    entries = []
    for sid in set(tally.counts) | set(tally.armed) | set(tally.violations):
        judged = tally.joined.get(sid, 0)
        entries.append({
            "id": sid,
            "count": tally.counts.get(sid, 0),
            "command_count": tally.commands.get(sid, 0),
            "armed_firings": tally.armed.get(sid, 0),
            "armed_unknown": tally.unknown.get(sid, 0),
            "violations": judged if tally.armed.get(sid) else None,
            "violations_unmatched": tally.violations.get(sid, 0) - judged,
            "last_fired": tally.last.get(sid),
            "counted_since": tally.since.get(sid),
        })
    return sorted(entries, key=lambda e: (-e["count"], e["id"]))


def _aggregate_firings(records: list[dict], rolled: Tally | None = None) -> dict:
    """Aggregate firing-log records into per-scar counts. Callers must pass
    records from ONE repo only, scar ids are per-repo sequential ints, so
    aggregating across repos sums different scars under one id (#137).

    `rolled` is that repo's gc rollup (#544). It joins the per-scar counts and
    compliance; every per-row measure below covers `records` alone."""
    from .disposition import DEMOTED_COOLDOWN, DEMOTED_PATH_ONLY  # one spelling, both sides
    live = Tally()   # what these rows count, the same way gc counts them
    violation_evidence_summarized = 0
    violation_evidence_unknown = 0
    demotions = 0
    # #284: WHY. path-only is the weak signal (file in scope, edit matched
    # nothing), cooldown is the strong one (content matched, suppressed to
    # avoid repeating). A row that predates `demotion_reasons` is UNKNOWN,
    # never folded into path-only, that is the flattering reading.
    demotions_path_only = 0
    demotions_cooldown = 0
    demotions_reason_unknown = 0
    # #286: the pre-truncation census. `count` on a row is min(matched,
    # top_k), so co-fires per edit were unrecordable until `matched` existed.
    # Unit is FIRING ROWS (one edit on one file), not scar-firings. A row
    # without the field is unknown, never a 1.
    census_known = 0
    census_unknown = 0
    census_total_sum = 0
    census_path_only_sum = 0
    edits_multi_fire = 0
    edits_observed = 0      # precheck passes recorded (#217 denominator)
    injected_edits = 0      # ...on which at least one reminder was shown
    zero_hit_edits = 0      # ...of which matched nothing
    # #294: the edit denominators above are EDIT rows only. A command firing
    # is not an observed edit: the command path returns early on no match, so
    # it can never contribute a zero-hit row and only ever adds to the
    # numerator. Rows without `anchor_kind` predate the field and go in
    # neither side; folding them into edits is the flattering reading.
    command_firings = 0
    firings_kind_unknown = 0
    # #277: verdict accounting. `expected` are joinable armed firings (an
    # armed_ids list with at least one id, plus an edit_id to join on);
    # `observed` are posttool rows that actually reached a verdict. Anything
    # that can be neither joined nor placed is UNPLACEABLE and is counted
    # apart, never folded into either side.
    verdict_expected_ids: set = set()
    verdict_seen_ids: set = set()
    verdicts_observed = 0
    verdicts_unplaceable = 0
    # #278: could each firing have refused the action? Read from the row and
    # never derived from `runtime`, so a host whose hook capability changes
    # cannot retroactively rewrite what old rows claimed.
    firings_block_capable = 0
    firings_advisory = 0
    firings_block_unknown = 0
    # #279: did the host actually hand us a context size? Shipping a field
    # that may never populate is how you get a blind column nobody notices,
    # so the population rate is itself reported. One command then answers
    # whether the signal exists on a given host, instead of an assumption
    # sitting in a design doc.
    firings_context_known = 0
    firings_context_unknown = 0
    for rec in records:
        live.add(rec)
        sids = rec.get("scar_ids", [])
        # #294: read once, used by every edit-scoped counter below. `is_edit`
        # is a positive test on the recorded value, never `!= "command"`,
        # which would silently absorb every legacy row into the edit side.
        kind = rec.get("anchor_kind")
        is_edit = kind == "edit"
        if isinstance(sids, list) and "scar_ids" in rec:
            if is_edit:
                edits_observed += 1
                if sids:
                    injected_edits += 1
                elif not holdout_entries(rec):
                    # Withholding every match leaves no shown ids but does
                    # not establish that zero-hit edits are being recorded.
                    zero_hit_edits += 1
            elif kind == "command":
                command_firings += 1
            else:
                firings_kind_unknown += 1
        if isinstance(sids, list) and sids:
            # #294: EDIT rows only. A command match is content-signal by
            # construction (match.py never matches a command on path), so
            # every command row pushes path_only_ratio toward 0 and
            # cofires_per_edit toward 1, both flattering, and neither is a
            # fact about editing. Kind-unknown rows are excluded too: a
            # per-edit mean over rows that may not be edits is not a mean.
            if is_edit:
                matched = rec.get("matched")
                total = matched.get("total") if isinstance(matched, dict) else None
                path_only = matched.get("path_only") if isinstance(matched, dict) else None
                if isinstance(total, int) and isinstance(path_only, int):
                    census_known += 1
                    census_total_sum += total
                    census_path_only_sum += path_only
                    if total >= 2:
                        edits_multi_fire += 1
                else:
                    census_unknown += 1
            armed = rec.get("armed_ids")
            eid = rec.get("edit_id")
            if not can_be_judged(rec):
                pass  # #571: no verdict is owed, so neither expected nor unplaceable
            elif isinstance(armed, list):
                # A verdict is owed only when something armed actually fired,
                # AND only when the row was written by a version that could
                # resolve it. The marker carries the second fact; armed_ids
                # alone carries only the first (hooks.VERDICT_EXPECTED_KEY).
                expects = rec.get(_VERDICT_EXPECTED_KEY)
                if any(isinstance(a, int) for a in armed):
                    if expects is not True:
                        # Predates the verdict mechanism, or explicitly
                        # expects nothing: unplaceable, never unresolved.
                        verdicts_unplaceable += 1
                    elif isinstance(eid, str) and eid:
                        verdict_expected_ids.add(eid)
                    else:
                        # Armed and expected, but no correlation key: it can
                        # be neither resolved nor called unresolved.
                        verdicts_unplaceable += 1
            else:
                # Missing or malformed: unplaceable, not unarmed. Blanket
                # tolerance per landmine #12, any shape appears in this log.
                # Predates armed_ids, so whether a verdict was owed is
                # unknowable. Counting it unresolved would make every
                # historical window look permanently broken (#266).
                verdicts_unplaceable += 1
        if isinstance(sids, list) and "scar_ids" in rec:
            # Counted per SCAR-FIRING, not per row, so these share the
            # `total_firings` denominator they are printed beside. Counting
            # rows here would put two different units in one sentence and
            # read as though the remainder were known.
            n = sum(1 for x in sids if isinstance(x, int))
            ctx = rec.get(_CONTEXT_BYTES_KEY)
            if isinstance(ctx, int) and not isinstance(ctx, bool):
                firings_context_known += n
            else:
                firings_context_unknown += n
            capable = rec.get("block_capable")
            if capable is True:
                firings_block_capable += n
            elif capable is False:
                firings_advisory += n
            else:
                # Missing or malformed: unknown. NOT advisory, a row that
                # predates the field says nothing about capability, and
                # reading it as "could not block" would understate a host
                # that could (landmine #12 tolerance, #266 convention).
                firings_block_unknown += n
        if rec.get("verdict_observed") is True:
            verdicts_observed += 1
            eid = rec.get("edit_id")
            if isinstance(eid, str) and eid:
                verdict_seen_ids.add(eid)
        dids = rec.get("demoted_ids", [])
        reasons = rec.get("demotion_reasons")
        if isinstance(dids, list):
            for d in dids:
                if not isinstance(d, int):
                    continue
                demotions += 1
                # str(id) keys: JSON has no int keys. A missing dict OR a
                # missing key is the same fact, this demotion's reason was
                # never recorded, and both land in unknown.
                reason = reasons.get(str(d)) if isinstance(reasons, dict) else None
                if reason == DEMOTED_PATH_ONLY:
                    demotions_path_only += 1
                elif reason == DEMOTED_COOLDOWN:
                    demotions_cooldown += 1
                else:
                    demotions_reason_unknown += 1
        vids = rec.get("violation_ids", [])
        if isinstance(vids, list):
            evidence = rec.get("violation_evidence")
            # Guard: violation_ids might be garbage in corrupted records,
            # skip the whole record unless it's a list, and skip any
            # non-int element within it, rather than coercing or crashing.
            for vid in vids:
                if isinstance(vid, int):
                    summary = evidence.get(str(vid)) if isinstance(evidence, dict) else None
                    if is_violation_summary(summary):
                        violation_evidence_summarized += 1
                    else:
                        violation_evidence_unknown += 1
    # A violation whose scar never fired on that target BEFORE the violation
    # was recorded is a RETRIEVAL miss: the hazard was hit but the scar was
    # never surfaced for that file. Deliberately window-free, "any earlier
    # firing on this target" needs no lookback constant, so no unvalidated
    # fitted parameter enters the metric (#54/#95 discipline). This is a
    # FLOOR, not a rate: misses on scars carrying no violation: pattern are
    # not observable from this log at all.
    total = Tally()
    if rolled is not None:
        total.merge(rolled)
    total.merge(live)
    retrieval_misses = 0
    for vid, target, vts in live.pending:
        first = total.fired_on.get((vid, target))
        if first is None or first > vts:
            retrieval_misses += 1

    # #373: V is "fired THEN violated" (Tally.settle). One without an armed
    # firing is a retrieval miss (the scar was never shown), already reported as
    # retrieval_misses, and folding it into V would let a retrieval failure
    # inflate an enforcement rate. It is counted apart, never dropped.
    total.settle(total.armed_first)
    violations_unmatched = sum(total.violations.values()) - sum(total.joined.values())

    per_scar = _per_scar_entries(total)
    # #237: posttool recording violations while precheck records NOTHING is
    # impossible in a healthy install, a scar cannot be violated on a file
    # without having been matchable on that same file a moment earlier. When
    # we see it, the instrument is disconnected (#236 held this state for a
    # month). This reports an OBSERVED impossibility; it is never a clean
    # bill of health, so an empty log is not "disconnected", it is silent.
    #
    # The denominator here is EVERY precheck row, not `edits_observed` (#294).
    # The question is whether the precheck hook recorded anything at all, and
    # a command row or a row that predates `anchor_kind` answers it just as
    # well as an edit row does. Narrowing this to edits would raise the alarm
    # on every log written before the field existed.
    precheck_rows = edits_observed + command_firings + firings_kind_unknown
    # After a gc the precheck rows can be gone while their firings are in the
    # rollup (#544): a violation with a recorded earlier firing is possible.
    # One without it still raises the alarm, so a hook that died later shows.
    explained = (rolled is not None and retrieval_misses == 0
                 and len(live.pending) == sum(live.violations.values()))
    instrument_disconnected = (bool(live.violations) and precheck_rows == 0
                               and not explained)
    if instrument_disconnected:
        # Every violation in such a window has no prior firing BY
        # CONSTRUCTION, so the miss count measures the broken install, not
        # retrieval. Refuse it, the way injection_rate is refused (#235).
        retrieval_misses = None

    agg = {"counts": total.counts, "per_scar": per_scar, "last_fired": total.last_fired,
            "compliance_raw": {
                "armed_by_scar": total.armed,
                "violations_by_scar": total.joined,
                "violations_unmatched": violations_unmatched,
                "verdicts_expected": len(verdict_expected_ids),
                "verdicts_observed": verdicts_observed,
                "verdicts_resolved": len(verdict_expected_ids & verdict_seen_ids),
            },
            "retrieval_misses": retrieval_misses,
            "demotions": demotions,
            "demotions_path_only": demotions_path_only,
            "demotions_cooldown": demotions_cooldown,
            "demotions_reason_unknown": demotions_reason_unknown,
            # path_only_ratio (_stage_ratios) is a PROXY for the false-anchor
            # rate, labelled as one wherever it renders: the true rate needs
            # ground truth about applicability that nothing here produces.
            "census_known": census_known,
            "census_unknown": census_unknown,
            "edits_multi_fire": edits_multi_fire,
            "edits_observed": edits_observed,
            # #294. `edits_observed`, `zero_hit_edits`, `injection_rate`,
            # `cofires_per_edit` and `path_only_ratio` are all EDIT-scoped;
            # these two name what was left out and why, so the excluded rows
            # are visible rather than merely absent.
            "command_firings": command_firings,
            "firings_kind_unknown": firings_kind_unknown,
            "armed_firings": sum(total.armed.values()),
            "armed_unknown": sum(total.unknown.values()),
            "violation_evidence_summarized": violation_evidence_summarized,
            "violation_evidence_unknown": violation_evidence_unknown,
            # #277: the posttool half's own liveness. `posttool_silent` is
            # ONE-DIRECTIONAL like every other health field here, it can show
            # the half is dead, and observing a verdict never certifies it
            # healthy, it only withdraws the alarm.
            "verdicts_expected": len(verdict_expected_ids),
            "verdicts_observed": verdicts_observed,
            "verdicts_unresolved": len(verdict_expected_ids - verdict_seen_ids),
            "verdicts_unplaceable": verdicts_unplaceable,
            "firings_block_capable": firings_block_capable,
            "firings_advisory": firings_advisory,
            "firings_block_unknown": firings_block_unknown,
            "firings_context_known": firings_context_known,
            "firings_context_unknown": firings_context_unknown,
            "posttool_silent": bool(verdict_expected_ids) and verdicts_observed == 0,
            "instrument_disconnected": instrument_disconnected,
            "last_fired_age_days": clock.age_in_days(total.last_fired),
            "total": sum(total.counts.values()),
            # The numerators a pooled ratio needs (_pool_stages). Not output.
            "rate_parts": {"injected_edits": injected_edits,
                           "zero_hit_edits": zero_hit_edits,
                           "census_total": census_total_sum,
                           "census_path_only": census_path_only_sum}}
    agg.update(_stage_ratios(agg, agg["rate_parts"],
                             zero_hits_logged=bool(zero_hit_edits)))
    return agg


ADVISORY_MIN_TOTAL = 20
ADVISORY_SHARE = 0.5


def _repo_findings(agg: dict, store: ScarStore | None) -> dict:
    """What only means something inside ONE repo: a bare scar id and a share of
    that repo's firings. `never_fired` needs the repo's scar files, so it is
    None, never [], when there is no store to read."""
    fired = [e for e in agg["per_scar"] if e["count"] > 0]
    never_fired = None
    if store is not None:
        armed = {s.id for _f, s in store.firing() if s.id is not None}
        never_fired = sorted(armed - set(agg["counts"]))
    total = agg["total"]
    return {
        "most_fired": fired[0]["id"] if fired else None,
        "never_fired": never_fired,
        "advisories": [
            {"id": e["id"], "share": round(e["count"] / total, 2),
             "note": ("likely over-broad, narrow the path anchor or rely on a "
                      "pattern/symbol anchor so it fires on relevant edits only")}
            for e in agg["per_scar"]
            if total > ADVISORY_MIN_TOTAL and e["count"] / total > ADVISORY_SHARE
        ],
    }


def _per_scar_line(entry: dict) -> str:
    """One scar's line, the same in every plain view."""
    line = f"#{entry['id']}: {entry['count']} fire(s)"
    if note := _violation_note(entry):
        line += f", {note}"
    return line


def _advisory_line(adv: dict) -> str:
    return f"advisory: #{adv['id']} = {int(adv['share'] * 100)}% of firings, {adv['note']}"


def _origin_ids(value: object) -> set[int]:
    """Each scar contributes at most once per target on a verdict row."""
    if not isinstance(value, list):
        return set()
    return {sid for sid in value if type(sid) is int and sid > 0}


@dataclass
class _OriginLink:
    """Evidence for one (repo, edit, target, scar) across hook deliveries."""
    runtime: str | None = None
    session: str | None = None
    precheck: int | None = None
    label: str | None = None
    observed: bool = False
    conflict: bool = False

    def add(self, row: dict, sid: int, precheck: int | None) -> None:
        # Neither runtime nor session is in call_identity. Every delivery
        # must agree before the verdict can inherit a label.
        runtime = row.get("runtime")
        if not isinstance(runtime, str) or not runtime or self.runtime not in (None, runtime):
            self.conflict = True
        else:
            self.runtime = runtime
        if "session_key" in row:
            session = row["session_key"]
            if not isinstance(session, str) or not session or self.session not in (None, session):
                self.conflict = True
            else:
                self.session = session

        if precheck is None:
            self.observed = True
            return
        if self.precheck not in (None, precheck):
            self.conflict = True
        self.precheck = precheck
        # A legacy delivery makes no claim. A new empty map explicitly
        # reports no label, which conflicts with a labeled delivery.
        if "violation_origin" not in row:
            return
        origins = row.get("violation_origin")
        label = origins.get(str(sid)) if isinstance(origins, dict) else None
        if label not in VIOLATION_ORIGINS or self.label not in (None, label):
            self.conflict = True
        else:
            self.label = label


def _origin_block(by_repo: dict[str, list[dict]],
                  duplicates: dict[tuple, list[dict]] | None = None) -> dict:
    """#561: count observed violations after the usual dedup and scope filters.

    Origin requires a unique precheck for this edit, target and scar. The
    earlier firing that suffices for compliance.V can belong to another edit.
    """
    per_scar = []
    for repo, records in sorted(by_repo.items()):
        links: dict[tuple, _OriginLink] = {}
        for index, first in enumerate(records):
            # Codex shares an edit id across every file in a patch. Without
            # an id or target, each retained verdict stands alone (Windsurf).
            call = (first.get("repo"), first.get("edit_id"), first.get("target"))
            joinable = all(isinstance(part, str) and part for part in call)
            others = duplicates.get(call_identity(first), ()) if duplicates else ()
            for row in (first, *others):
                version = row.get("violation_origin_version")
                if (type(version) is int and version == VIOLATION_ORIGIN_VERSION
                        and row.get("verdict_observed") is True):
                    ids = _origin_ids(row.get("violation_ids"))
                    source = None
                elif (joinable and row.get("anchor_kind") == "edit"
                      and "verdict_observed" not in row and "violation_ids" not in row):
                    ids = _origin_ids(row.get("armed_ids")) & _origin_ids(row.get("scar_ids"))
                    ids.update(held_out_ids(row, armed_only=True))
                    source = index  # two distinct prechecks make the link ambiguous
                else:
                    continue
                for sid in ids:
                    key = (call if joinable else index, sid)
                    links.setdefault(key, _OriginLink()).add(row, sid, source)

        counts: dict[int, dict[str, int]] = {}
        for (_, sid), link in links.items():
            if not link.observed:
                continue
            label = link.label if link.label and not link.conflict else "unjoined"
            bucket = counts.setdefault(sid, dict.fromkeys((*VIOLATION_ORIGINS, "unjoined"), 0))
            bucket[label] += 1
        per_scar.extend({"repo": repo, "id": sid, **bucket}
                        for sid, bucket in sorted(counts.items()))
    return {"per_scar": per_scar}


def _compliance_block(parts: list[tuple[str, dict]]) -> dict:
    """The compliance result (#373): F armed firings, V violations that
    followed an armed firing, V/F, verdict completeness, and the dominant-scar
    cut. ONE code path for every scope: a single repo is a one-part list, a
    repository set is several, and --all-repos calls it once per repo.

    `parts` is (repo key, aggregate) pairs. Counts are SUMMED across parts and
    the rate is computed once from the sums, so a rate is never averaged. A
    scar is identified by (repo, id), because ids are per-repo and a bare id
    would fuse two different scars into one. Nothing here is a threshold: the
    block always reports the top scar's share and the excluded figures, and
    deciding what counts as dominant belongs to a pre-registration.
    """
    f_by: dict[tuple[str, int], int] = {}
    v_by: dict[tuple[str, int], int] = {}
    unmatched = expected = observed = resolved = 0
    for repo_key, agg in parts:
        raw = agg["compliance_raw"]
        for sid, n in raw["armed_by_scar"].items():
            f_by[(repo_key, sid)] = f_by.get((repo_key, sid), 0) + n
        for sid, n in raw["violations_by_scar"].items():
            v_by[(repo_key, sid)] = v_by.get((repo_key, sid), 0) + n
        unmatched += raw["violations_unmatched"]
        expected += raw["verdicts_expected"]
        observed += raw["verdicts_observed"]
        resolved += raw["verdicts_resolved"]
    f_total = sum(f_by.values())
    v_total = sum(v_by.values())

    def ratio(v: int, f: int):
        # Refused, not zero: V/F over no armed firings is not "perfect
        # compliance", it is no measurement.
        return round(v / f, 3) if f else None

    top = {"repo": None, "id": None, "share": None, "F": None, "V": None,
           "rate": None}
    if f_total:
        # Ties go to the lowest id (then repo key), so the cut is reproducible.
        key = min(f_by, key=lambda k: (-f_by[k], k[1], k[0]))
        f_top, v_top = f_by[key], v_by.get(key, 0)
        top = {"repo": key[0], "id": key[1], "share": round(f_top / f_total, 3),
               "F": f_total - f_top, "V": v_total - v_top,
               "rate": ratio(v_total - v_top, f_total - f_top)}
    return {"F": f_total, "V": v_total, "rate": ratio(v_total, f_total),
            "violations_unmatched": unmatched,
            "verdicts_expected": expected, "verdicts_observed": observed,
            "verdicts_resolved": resolved,
            # resolved, not observed: a verdict row that joins to no expected
            # firing must not push completeness past 1.
            "verdict_completeness": round(resolved / expected, 3) if expected else None,
            "top_scar": top}


def _compliance_lines(block: dict) -> list[str]:
    """One human line for the compliance block, shared by every renderer."""
    c = block.get("compliance")
    if not c:
        return []
    rate = "n/a" if c["rate"] is None else f"{c['rate']:.1%}"
    line = f"compliance: {c['V']} violation(s) / {c['F']} armed firing(s) = {rate}"
    if c["verdict_completeness"] is not None:
        line += (f"; verdicts {c['verdicts_resolved']}/{c['verdicts_expected']} "
                 f"resolved ({c['verdict_completeness']:.1%})")
        if block.get("rollup", {}).get("firings"):
            line += " among rows still in the log"
    if c["violations_unmatched"]:
        line += (f"; {c['violations_unmatched']} violation(s) with no earlier armed "
                 "firing on that target (retrieval misses, not counted)")
    top = c["top_scar"]
    if top["id"] is not None:
        excl = "n/a" if top["rate"] is None else f"{top['rate']:.1%}"
        line += (f"; top scar #{top['id']} = {top['share']:.1%} of F; "
                 f"without it {top['V']}/{top['F']} = {excl}")
    return [line]


def _rollup_block(rolled: Rolled, keys: list[str], window: tuple | None) -> dict:
    """What the gc rollup adds to these repos (#544). A window cannot split a
    rollup by date, so it takes nothing and says what it may have left out."""
    tallies = [rolled.repos[k] for k in keys if k in rolled.repos]
    firings = left_out = left_out_violations = 0
    for tally in tallies:
        n = sum(tally.counts.values())
        if window is None:
            firings += n
        elif tally.overlaps(*window):
            left_out += n
            left_out_violations += sum(tally.violations.values())
    since = [t.counted_since for t in tallies if t.counted_since]
    through = [t.through for t in tallies if t.through]
    return {"firings": firings, "left_out": left_out,
            "left_out_violations": left_out_violations,
            "counted_since": min(since, key=placed) if since else None,
            "through": max(through, key=placed) if through else None,
            "unreadable": rolled.unreadable}


def _rollup_lines(block: dict, total_firings: int) -> list[str]:
    """What the rollup did to the numbers above, shared by every renderer."""
    r = block["rollup"]
    lines = []
    if r["unreadable"]:
        lines.append(f"rollup: {r['unreadable']} row(s) this version of Scar cannot "
                     "read; what they hold is not counted here")
    if r["firings"]:
        lines.append(
            f"rollup: {r['firings']} of {total_firings} firing(s) come from the gc rollup "
            f"(rows {r['counted_since'] or 'undated'} to {r['through'] or 'undated'}); "
            "capability, retrieval, demotions, co-fires, verdicts, evidence, violation "
            "origin and holdout cover only rows still in the log")
    if r["left_out"] or r["left_out_violations"]:
        lines.append(
            f"rollup: {r['left_out']} firing(s) and {r['left_out_violations']} violation(s) "
            "trimmed by gc were left out, a window cannot split them; a violation "
            "whose firing was trimmed reads as unmatched")
    return lines


def _say_stats_window(label: str, window: dict | None) -> None:
    """The line that names a --since/--until window, and how many records the
    window left out for want of a usable timestamp."""
    if window is None:
        return
    excluded = (f" ({window['excluded_undated']} record(s) excluded: no usable timestamp)"
                if window["excluded_undated"] else "")
    output.say(output.fmt("{}: window {} .. {}{}", label, window["since"] or "start",
                          window["until"] or "now", excluded))


def _prereg_digest(path: str) -> str:
    """Hash only a plan explicitly supplied on the command line."""
    import hashlib

    plan = Path(path).expanduser()
    if not plan.is_file():
        raise OSError("expected a readable regular file")
    digest = hashlib.sha256()
    with plan.open("rb") as stream:
        while chunk := stream.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _cmd_stats(args) -> int:
    """Aggregate the firing log the precheck hook writes (#106): total
    firings, per-scar counts, the most-fired scar, the last-fired timestamp,
    and which currently-firing scars have never fired. The log is
    machine-global but scar ids are per-repo, so the default view is scoped
    to the current repo's records (#137); --all-repos shows every repo,
    grouped, never merging ids across repos. FIRING COUNTS only, this cannot
    report whether the agent honored an injected scar, only that it was shown
    to it (unobservable from inside the hook)."""
    from .hooks import firing_log_path

    if getattr(args, "root", None) is not None and (
            getattr(args, "all_repos", False) or getattr(args, "repo", None)):
        return _refuse(args, "--root pins one store; --repo/--all-repos select "
                             "repositories from the log", stderr=True)

    prereg_digest = None
    if getattr(args, "prereg_file", None) is not None:
        try:
            prereg_digest = _prereg_digest(args.prereg_file)
        except (OSError, RuntimeError, ValueError) as exc:
            return _refuse(args, f"--prereg-file: {exc}", stderr=True)

    log_path = firing_log_path()
    duplicates: dict[tuple, list[dict]] = {}
    deliveries = []
    rolled = Rolled()
    records = _read_firing_log(log_path, duplicates=duplicates, deliveries=deliveries,
                               rolled=rolled)

    # Window BEFORE any metric runs, so injection_rate and retrieval_misses are
    # computed by the same code that computes them unwindowed (#258). A bad
    # bound is an error, never a silently ignored filter, a typo'd date that
    # quietly widened the window would corrupt a pre-registered measurement.
    lo = hi = None
    since, until = getattr(args, "since", None), getattr(args, "until", None)
    for text, end_of_day, flag in ((since, False, "--since"), (until, True, "--until")):
        if text is None:
            continue
        parsed = _parse_window_bound(text, end_of_day=end_of_day)
        if parsed is None:
            return _refuse(args, f"{flag}: not an ISO date or datetime: {text!r}",
                           stderr=True)
        if flag == "--since":
            lo = parsed
        else:
            hi = parsed
    if lo is not None and hi is not None and lo > hi:
        return _refuse(args, f"--since ({since}) is after --until ({until})",
                       stderr=True)
    records, excluded_undated = _filter_window(records, lo, hi)
    studies = holdout_deliveries(deliveries, lambda row: bool(_filter_window([row], lo, hi)[0]))
    window = ({"since": since, "until": until,
               "excluded_undated": excluded_undated}
              if (lo is not None or hi is not None) else None)
    bounds = (lo, hi) if window is not None else None

    if getattr(args, "all_repos", False):
        return _stats_all_repos(records, log_path, args, window, duplicates=duplicates,
                                studies=studies, prereg_digest=prereg_digest,
                                rolled=rolled, bounds=bounds)

    if getattr(args, "repo", None):
        return _stats_repo_set(records, log_path, args, window, duplicates=duplicates,
                               studies=studies, prereg_digest=prereg_digest,
                               rolled=rolled, bounds=bounds)

    store = _require_store(args)
    if store is None:
        return 1

    # Scope to this repo: the hook stamps each record with str(store.root)
    # (resolved), so exact string match is the same resolution on both sides.
    # Records missing the field can't be attributed, excluded, not guessed.
    repo_key = str(store.root)
    scoped = [r for r in records if r.get("repo") == repo_key]
    agg = _aggregate_firings(scoped, rolled.repos.get(repo_key) if window is None else None)
    per_scar, last_fired = agg["per_scar"], agg["last_fired"]
    findings = _repo_findings(agg, store)
    most_fired, never_fired = findings["most_fired"], findings["never_fired"]

    data = {
        "repo": repo_key,
        "total_firings": agg["total"],
        "per_scar": per_scar,
        "most_fired": most_fired,
        "last_fired": last_fired,
        "never_fired": never_fired,
        **_stage_block(agg),
        **_health_block(agg),
        "compliance": _compliance_block([(repo_key, agg)]),
        "violation_origin": _origin_block({repo_key: scoped}, duplicates),
        "holdout": _holdout_block(studies, [repo_key], prereg_digest),
        "advisories": findings["advisories"],
        "rollup": _rollup_block(rolled, [repo_key], bounds),
    }
    if window is not None:
        data["window"] = window

    def plain():
        _say_stats_window("scar stats", window)
        output.say(output.fmt(
            "scar stats: {} firing(s) recorded for {} ({})",
            data['total_firings'], repo_key, log_path))
        for e in per_scar:
            output.say(output.fmt("  {}", _per_scar_line(e)))
        if most_fired is not None:
            output.say(output.fmt("  most-fired: #{}", most_fired))
        if last_fired:
            output.say(output.fmt("  last fired: {}", last_fired))
        if never_fired:
            output.say(output.fmt("  never fired: {}", ", ".join(f"#{i}" for i in never_fired)))
        for line in _health_lines(data):
            output.say(output.fmt("  {}", line))
        for line in _stage_lines(data, _observed_violations(data["compliance"]),
                                 data["total_firings"]):
            output.say(output.fmt("  {}", line))
        if _wants_tripwire_note(per_scar):
            output.say(output.fmt("  {}", NOT_MEASURABLE_NOTE))
        for adv in data["advisories"]:
            output.say(output.fmt("  {}", _advisory_line(adv)))
        output.say(output.fmt("  {}", RETRIEVAL_FLOOR_NOTE))
        output.say("  note: firing + violation counts, whether the agent honored an "
              "injected scar is unobservable from inside the hook")

    output.render(data=data, tty=lambda: _stats_rich(data), plain=plain)
    return 0


def _stats_all_repos(records: list[dict], log_path: Path, args,
                     window: dict | None = None, *,
                     studies: dict, duplicates: dict[tuple, list[dict]] | None = None,
                     prereg_digest: str | None = None,
                     rolled: Rolled, bounds: tuple | None) -> int:
    """Machine-global stats view (#137): one group per repo recorded in the
    log, each aggregated independently. Ids are NEVER merged across repos,
    a foreign repo's #1 is a different scar than this repo's #1. Repo-local
    surfaces (never-fired, advisories, most-fired) don't apply here; they
    need a .scars/ store to mean anything."""
    by_repo: dict[str, list[dict]] = {}
    for rec in records:
        by_repo.setdefault(tally_repo_key(rec), []).append(rec)

    groups = []
    for repo_key in sorted(by_repo.keys() | studies.keys() | rolled.repos.keys()):
        holdout = _holdout_block(studies, [repo_key], prereg_digest)
        rollup = _rollup_block(rolled, [repo_key], bounds)
        from_rollup = (repo_key in rolled.repos if bounds is None
                       else rollup["left_out"] or rollup["left_out_violations"])
        if repo_key not in by_repo and not holdout["active"] and not from_rollup:
            continue
        agg = _aggregate_firings(by_repo.setdefault(repo_key, []),
                                 rolled.repos.get(repo_key) if bounds is None else None)
        groups.append({"repo": repo_key, "total_firings": agg["total"],
                       "per_scar": agg["per_scar"],
                       "last_fired": agg["last_fired"],
                       **_stage_block(agg), **_health_block(agg),
                       "compliance": _compliance_block([(repo_key, agg)]),
                       "violation_origin": _origin_block({repo_key: by_repo[repo_key]}, duplicates),
                       "holdout": holdout, "rollup": rollup})
    groups.sort(key=lambda g: (-g["total_firings"], g["repo"]))
    data = {"all_repos": True, "repos": groups}
    if window is not None:
        data["window"] = window

    def plain():
        _say_stats_window("scar stats --all-repos", window)
        output.say(output.fmt("scar stats --all-repos: {} repo(s) in {}", len(groups), log_path))
        for g in groups:
            output.say(output.fmt("  {}: {} firing(s)", g['repo'], g['total_firings']))
            for e in g["per_scar"]:
                output.say(output.fmt("    {}", _per_scar_line(e)))
            for line in _health_lines(g):
                output.say(output.fmt("    {}", line))
            for line in _stage_lines(g, _observed_violations(g["compliance"]),
                                     g["total_firings"]):
                output.say(output.fmt("    {}", line))
        output.say("  note: ids are per-repo, the same number in two repos is "
              "two different scars")
        if _wants_tripwire_note(e for g in groups for e in g["per_scar"]):
            output.say(output.fmt("  {}", NOT_MEASURABLE_NOTE))
        output.say(output.fmt("  {}", RETRIEVAL_FLOOR_NOTE))

    output.render(data=data, tty=lambda: _stats_all_repos_rich(data, log_path), plain=plain)
    return 0


def _resolve_repo_key(path_text: str) -> tuple[str, ScarStore | None]:
    """The key the hook stamps on a record for the repo at `path_text`, and the
    store found there: the resolved store root when there is one, else the
    resolved path itself and None. A path with no store is not an error: it
    selects no records, and the block says so with zeros rather than refusing."""
    p = Path(path_text).expanduser().resolve()
    store = ScarStore.discover(p) if p.exists() else None
    return (str(store.root) if store is not None else str(p)), store


def _stats_repo_set(records: list[dict], log_path: Path, args,
                    window: dict | None = None, *,
                    studies: dict, duplicates: dict[tuple, list[dict]] | None = None,
                    prereg_digest: str | None = None,
                    rolled: Rolled, bounds: tuple | None) -> int:
    """Repository-set scope (#373): `--repo PATH` (repeatable). Records are
    filtered to the set BEFORE any metric runs, the same way the window is, so
    the compliance block is computed by the code that computes it for one repo.
    Each repo is aggregated on its own, by the code the other views use. Counts
    are then pooled (`_pool_stages`, `_compliance_block`); scar ids are never
    merged across repos, so every `per_scar` entry names its repo, and
    `per_repo` holds what only means something inside one repo (#568)."""
    stores = dict(_resolve_repo_key(t) for t in args.repo)
    keys = sorted(stores)
    selected = set(keys)
    by_repo: dict[str, list[dict]] = {k: [] for k in keys}
    for rec in records:
        repo = rec.get("repo")
        if isinstance(repo, str) and repo in selected:
            by_repo[repo].append(rec)
    parts = [(k, _aggregate_firings(by_repo[k],
                                    rolled.repos.get(k) if bounds is None else None))
             for k in keys]
    last = [a["last_fired"] for _k, a in parts if a["last_fired"]]
    last_fired = max(last) if last else None
    per_scar = sorted(({"repo": k, **e} for k, a in parts for e in a["per_scar"]),
                      key=lambda e: (-e["count"], e["id"], e["repo"]))
    per_repo = [{"repo": k, "total_firings": a["total"], "last_fired": a["last_fired"],
                 **_stage_block(a), **_health_block(a),
                 **_repo_findings(a, stores[k])}
                for k, a in parts]
    data = {
        "repo": ", ".join(keys),
        "repo_set": True,
        "repos": keys,
        "total_firings": sum(a["total"] for _k, a in parts),
        "last_fired": last_fired,
        "per_scar": per_scar,
        "per_repo": per_repo,
        **_pool_stages([a for _k, a in parts], last_fired),
        "compliance": _compliance_block(parts),
        "violation_origin": _origin_block(by_repo, duplicates),
        "holdout": _holdout_block(studies, keys, prereg_digest),
        "rollup": _rollup_block(rolled, keys, bounds),
    }
    if window is not None:
        data["window"] = window

    def plain():
        _say_stats_window("scar stats", window)
        output.say(output.fmt(
            "scar stats: {} firing(s) recorded across {} repo(s) ({})",
            data['total_firings'], len(keys), log_path))
        # Scars and health warnings sit under their repo; the stage lines
        # after them are pooled.
        for g in per_repo:
            output.say(output.fmt("  {}", g["repo"]))
            for e in per_scar:
                if e["repo"] == g["repo"]:
                    output.say(output.fmt("    {}", _per_scar_line(e)))
            if g["never_fired"]:
                output.say(output.fmt("    never fired: {}",
                                      ", ".join(f"#{i}" for i in g["never_fired"])))
            for line in _health_lines(g):
                output.say(output.fmt("    {}", line))
            for adv in g["advisories"]:
                output.say(output.fmt("    {}", _advisory_line(adv)))
        for line in _stage_lines(data, _observed_violations(data["compliance"]),
                                 data["total_firings"]):
            output.say(output.fmt("  {}", line))
        output.say("  note: scars are counted per (repo, id); ids are not merged "
              "across repos and rates are computed from pooled counts")
        if _wants_tripwire_note(per_scar):
            output.say(output.fmt("  {}", NOT_MEASURABLE_NOTE))
        output.say(output.fmt("  {}", RETRIEVAL_FLOOR_NOTE))

    output.render(data=data, tty=plain, plain=plain)
    return 0


def _cmd_gc(args) -> int:
    """Clean machine state (~/.scar/state/ or SCAR_STATE_DIR), report
    repo hygiene. Posture (#115): machine state is regenerable, so gc ACTS on
    it (deletes stale drafted-* markers, truncates firing-log.jsonl keeping the
    trimmed counts, #544); .scars/
    is human-gated, so gc only ever REPORTS on it: candidate ages and a
    leftover pre-#341 fp-log.txt; never writes there (same ethos as
    promote/reanchor). The fp-log itself is state-dir data since #341 and is
    reported, never pruned."""
    from .hooks import firing_log_path, fp_log_path
    from . import state as state_mod
    from . import gc as gc_mod

    store = _require_store(args)
    if store is None:
        return 1

    dry_run = args.dry_run
    state_dir = state_mod.state_dir()
    removed_markers = gc_mod.prune_markers(state_dir, args.days, dry_run=dry_run)
    folded, busy = gc_mod.compact_firing_log(
        firing_log_path(), args.max_firings, dry_run=dry_run)
    dropped_firings = folded.dropped
    from .firing_log import candidate_activity_path
    dropped_candidate_rows = gc_mod.truncate_firing_log(
        candidate_activity_path(), args.max_firings, dry_run=dry_run)
    candidates = gc_mod.candidate_ages(store)
    fp_log = gc_mod.fp_log_report(store, fp_log_path(store))

    data = {
        "removed_markers": len(removed_markers),
        "dropped_firings": dropped_firings,
        # #544: the dropped rows' scar-firings are kept as counts. An
        # unreadable rollup row or a log that never held still drops nothing.
        "folded_firings": folded.firings,
        "rollup_unreadable": folded.unreadable,
        "log_busy": busy,
        # The candidate-activity file is capped on its own with the same
        # --max-firings, so its rows can never evict a firing-log line (#536).
        "dropped_candidate_rows": dropped_candidate_rows,
        "dry_run": dry_run,
        "candidates": candidates,
        "fp_log": fp_log,
    }

    def plain():
        verb = "would remove" if dry_run else "removed"
        fverb = "would drop" if dry_run else "dropped"
        output.say(output.fmt(
            "scar gc: {} {} stale marker(s) (older than {}d) in {}",
            verb, data['removed_markers'], args.days, state_dir))
        output.say(output.fmt(
            "  firing log: {} {} line(s) (kept newest {})",
            fverb, dropped_firings, args.max_firings))
        for line in _gc_rollup_lines(data):
            output.say(output.fmt("  {}", line))
        output.say(output.fmt(
            "  candidate activity: {} {} row(s) (kept newest {})",
            fverb, dropped_candidate_rows, args.max_firings))
        output.say(output.fmt("  {} candidate(s) pending review", len(candidates)))
        for c in candidates:
            output.say(output.fmt("    {}, {}d old{}", c['name'], c['age_days'],
                                  " (amendment)" if c["amendment"] else ""))
        if candidates:
            output.say("    review with `scar promote <path>` or delete rejected files")
        for line in _fp_log_lines(fp_log):
            output.say(output.fmt("  {}", line))

    output.render(data=data, tty=lambda: _gc_rich(data, days=args.days,
                                       max_firings=args.max_firings, state_dir=state_dir),
                  plain=plain)
    return 0


def _cmd_draft_check(args) -> int:
    """Universal authoring trigger (#117): transcript-free abandonment
    detection from git evidence, for any runtime (not just Claude Code's
    stop_drafter). Advisory only, ALWAYS returns 0, whatever happens; a
    hook can't gate a commit that already landed, and a direct human
    invocation should never fail a shell script that chains it."""
    from . import draftcheck
    from .hooks import record_hook_failure
    from . import state as state_mod

    # One outcome, one render (#489). `data` is whatever was computed: with no
    # verdict `triggered` is null (SPEC 9.2: never a confident false) and
    # `reason` says why ("not_git_repo" | "throttled" | "error"); with a verdict
    # the real `triggered` and counts stay, and `reason` is added only when
    # something stopped the nudge ("no_store" | "error"). tty/plain stay silent
    # on every such path, so only --json shows it and the human and hook bytes
    # are what they were when these paths simply returned.
    data: dict = {"triggered": None}
    tty = plain = _silent
    touch = False

    try:
        state_dir = state_mod.state_dir()
        repo = Path.cwd()

        if args.from_hook and draftcheck.is_throttled(state_dir, repo):
            data["reason"] = "throttled"  # nudged within the last hour; don't re-analyze
        else:
            result = draftcheck.analyze(state_dir, repo)
            if result is None:
                data["reason"] = "not_git_repo"  # or git unusable here, never a crash
            else:
                data = {"triggered": result.triggered, **result.signal_counts()}
                if result.triggered:
                    store = _store_for(args)
                    if store is None:
                        data["reason"] = "no_store"  # nowhere to write a candidate
                    else:
                        text = draftcheck.contract_text(store, result)
                        data["message"] = text

                        def plain():
                            output.say(text)

                        def tty():
                            output.show(output.panel(
                                text, title="scar draft-check", border_style="yellow"))

                        touch = args.from_hook
    except Exception as exc:
        record_hook_failure("draft-check", exc)
        _draft_check_say(args, exc)
        data["reason"] = "error"  # keeps any verdict computed before the failure
        tty = plain = _silent
        touch = False

    # The one render. Its own failure (a closed stdout, a broken pipe) is
    # recorded like any other, and there is no second render to follow it, so
    # --json can never carry more than one object. The throttle is touched
    # only after a real nudge went out.
    try:
        output.render(data=data, tty=tty, plain=plain)
        if touch:
            draftcheck.touch_throttle(state_dir, repo)
    except Exception as exc:
        record_hook_failure("draft-check", exc)
        _draft_check_say(args, exc)
    return 0


def _draft_check_say(args, exc: Exception) -> None:
    """Contract (issue #117): advisory only, ALWAYS exit 0. A hook can't gate
    a commit that already landed, and no internal failure here (bad
    SCAR_STATE_DIR, git surprises, whatever) may propagate, same fail-open
    posture as hooks.py's precheck (#91). Recorded, never discarded (#420); a
    human at a terminal also gets one stderr line, the hook gets none so it
    never pollutes a commit (callers record first). The line goes through
    output.diagnostic, which writes nothing when there is no stderr, so it can
    never land on stdout and corrupt --json."""
    from .hooks import hook_failures_path, record_hook_failure

    if args.from_hook:
        return
    try:
        output.diagnostic(f"scar draft-check: internal error ({type(exc).__name__}: "
                          f"{str(exc)[:200]}), recorded in {hook_failures_path()}; "
                          "exit code stays 0")
    except Exception as werr:
        record_hook_failure("draft-check", werr)


def _silent() -> None:
    return None


def _cmd_inject(args) -> int:
    """Machine mode for hooks: JSON additionalContext or silence."""
    store = _store_for(args)
    pinned = getattr(args, "root", None) is not None
    if store is None:  # unpinned only: a pinned root raises RootRefused
        return 0  # hooks must never fail the edit
    outside = _outside_root(args, store, [args.path] if args.path else [])
    if outside is not None:
        print(outside, file=sys.stderr)
        return 1
    # Max 3 injected is a format-level guarantee (see SPEC), not a tuning
    # knob, clamp so no caller can widen the fatigue budget (#91).
    top_k = min(args.top_k, 3)
    # Pre-cut total for the header (#321). None where no honest count exists.
    matched_total: int | None = None
    if args.diff:
        try:
            diff_text = Path(args.diff).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError):
            # ValueError covers NUL-byte paths; a hook must never crash on
            # whatever lands in --diff, fall back to treating it as text
            diff_text = args.diff
        outside = _outside_root(args, store, [t for t, _c in _diff_targets(diff_text)])
        if outside is not None:
            print(outside, file=sys.stderr)
            return 1
        matches, matched_total = rank_diff_with_total(store, diff_text, top_k=top_k)
    elif getattr(args, "shell_command", None):
        from .match import rank_and_census_for_command
        matches, cmd_census = rank_and_census_for_command(
            store, args.shell_command, top_k=top_k)
        matched_total = cmd_census.total
    elif args.path:
        matches, edit_census = rank_and_census_for_edit(
            store, (store.root / args.path).resolve() if pinned else Path(args.path).resolve(),
            args.content or "", top_k=top_k)
        matched_total = edit_census.total if edit_census else None
    else:
        matches = []
    shown = render_inputs(dispose(matches, PULL), matched_total)
    context = injection_context(shown.full, store.broken(), store.scars_dir,
                                demoted=shown.demoted,
                                matched_total=shown.visible_total)
    if context:
        output.machine(json.dumps({"hookSpecificOutput": {
            "hookEventName": args.hook_event, "additionalContext": context}}))
    return 0


# Per-section display: section key -> (heading, one-line formatter). The
# formatters omit the leading "- " and the [id score] prefix; _cmd_harvest
# adds those uniformly so both the sectioned and --top-k views match.
_HARVEST_SECTIONS = [
    ("reverts", "Revert-shaped commits (deadend candidates)",
     lambda c: f"`{c['commit']}` {c['date']}, {c['subject']}"),
    ("deleted_components", "Components tried then deleted (deadend candidates)",
     lambda c: f"**{c['component']}** died {c['died']} (`{c['death_commit']}` {c['death_subject']})"),
    ("flapping", "Flapping values A->B->A (fence candidates)",
     lambda c: f"`{c['file']}` **{c['key']}**: {c['sequence']}"),
    ("comments", "Comment archaeology (fence candidates)",
     lambda c: f"`{c['location']}`, {c['text']}"),
]
_HARVEST_FMT = {key: fmt for key, _title, fmt in _HARVEST_SECTIONS}


def _harvest_line(section_key: str, c: dict) -> str:
    """One rendered candidate line: id + score prefix the human-readable body.
    The id is what `scar harvest --label` consumes; score is the rank key."""
    return f"- [{c['id']} score {c['score']:.1f}] {_HARVEST_FMT[section_key](c)}"


# Labels JSONL lives under the harvested repo at .scars/harvest-labels.jsonl.
# It used to default to experiments/harvest/labels.jsonl, which leaked an
# untracked experiments/ directory into every adopter's working tree (#106),
# .scars/ is already the repo-owned, human-gated home for scar data. Tests set
# LABELS_PATH_OVERRIDE to a tmp path so they never touch the real file.
LABELS_PATH_OVERRIDE: Path | None = None
_OLD_LABELS_RELPATH = Path("experiments") / "harvest" / "labels.jsonl"
_VALID_LABELS = ("keep", "discard")


def _labels_path(repo: Path) -> Path:
    """Resolve where NEW label judgements are appended. Override wins (tests);
    otherwise .scars/harvest-labels.jsonl under the harvested repo root. Never
    writes to the pre-#106 location, see _labels_read_path for the read-side
    fallback that keeps existing local label sets from being orphaned."""
    if LABELS_PATH_OVERRIDE is not None:
        return LABELS_PATH_OVERRIDE
    return repo / ".scars" / "harvest-labels.jsonl"


def _labels_read_path(repo: Path) -> Path:
    """Resolve where labels are READ from. Same as _labels_path, except: if
    the new path doesn't exist yet but the old (pre-#106) path does, read the
    old path, so a local label set recorded before this change still counts
    instead of silently reporting 'no labels'."""
    if LABELS_PATH_OVERRIDE is not None:
        return LABELS_PATH_OVERRIDE
    new_path = _labels_path(repo)
    old_path = repo / _OLD_LABELS_RELPATH
    if not new_path.exists() and old_path.exists():
        return old_path
    return new_path


def _harvest_candidate_ids(repo: Path) -> set[str]:
    """All candidate ids the current harvest of `repo` produces, the valid set
    --label may reference (mirrors orphan --apply validating --id)."""
    from .harvest import harvest
    result = harvest(repo)
    return {c["id"] for cands in result.values() for c in cands}


def _harvest_label(repo: Path, args) -> int:
    cid, label = args.label
    if label not in _VALID_LABELS:
        output.say(output.fmt(
            "invalid label '{}'; use one of: {} (precision@N counts only "
            "keep/discard, a third value corrupts it)",
            label, ', '.join(_VALID_LABELS)))
        return 1
    if cid not in _harvest_candidate_ids(repo):
        output.say(output.fmt(
            "id '{}' is not a harvest candidate of {}, run `scar harvest` to "
            "list valid ids; nothing recorded",
            cid, repo.name))
        return 1
    record = {
        "id": cid,
        "label": label,
        "note": args.note,
        "date": clock.today(),
        "repo": repo.name,
    }
    path = _labels_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    output.say(output.fmt("recorded {} for {} -> {}", label, cid, path))
    return 0


# Below this many labels the heuristic weights are still intuition (see the
# tuning note in harvest.py), precision@N is reported but flagged as unstable.
_CALIBRATION_THRESHOLD = 50
_DEFAULT_PRECISION_NS = [5, 10, 20]


def _load_labels(path: Path) -> dict[str, str]:
    """Read labels.jsonl into {id: label}; last write wins (a re-label supersedes).
    Missing file or malformed lines are skipped, reporting must never crash."""
    labels: dict[str, str] = {}
    if not path.exists():
        return labels
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        cid, lab = rec.get("id"), rec.get("label")
        if cid and lab:
            labels[cid] = lab
    return labels


def _parse_at(spec: str | None) -> list[int]:
    """Parse --at '5,10,25' → [5,10,25]; falls back to the default N set."""
    if not spec:
        return _DEFAULT_PRECISION_NS
    ns = [int(t) for t in spec.split(",") if t.strip().isdigit()]
    return ns or _DEFAULT_PRECISION_NS


def _harvest_precision(repo: Path, args) -> int:
    """Report precision@N of the harvest ranking against labels.jsonl, with the
    base rate (no-ranking baseline) and lift, so the scorer's value is measurable."""
    from .harvest import harvest, precision_report
    result = harvest(repo)
    flat = [c for cands in result.values() for c in cands]
    flat.sort(key=lambda c: c["score"], reverse=True)

    labels = _load_labels(_labels_read_path(repo))
    if not labels:
        output.say(output.fmt(
            "no labels yet for {}, run `scar harvest --label <id> keep|discard` "
            "to start ({})",
            repo.name, _labels_path(repo)))
        return 0

    rep = precision_report(flat, labels, _parse_at(args.at))
    output.say(output.fmt(
        "# Harvest precision, {} ({} candidates, {} labeled)",
        repo.name, rep['total'], rep['labeled']))
    output.say(output.fmt("base rate (all labeled): {:.2f}", rep['base_rate']))
    for e in rep["at"]:
        sign = "+" if e["lift"] >= 0 else ""
        output.say(output.fmt(
            "precision@{}: {:.2f}  (lift {}{:.2f}, {}/{} labeled)",
            e['n'], e['precision'], sign, e['lift'], e['labeled_in_top'], e['n']))
    if rep["labeled"] < _CALIBRATION_THRESHOLD:
        output.say(output.fmt(
            "note: {} labels, weights uncalibrated until ~{}; precision "
            "unstable, treat lift as directional",
            rep['labeled'], _CALIBRATION_THRESHOLD))
    return 0


# --- harvest --write (#136: cold-start bridge) -----------------------------
# Mined candidates are ~13% precision; the cap keeps a first run from burying
# the reviewer in dozens of mostly-noise drafts.
_WRITE_CAP = 20

# Section -> scar type, mirroring the section titles rendered above: reverts
# and deletions read as tried-and-failed (deadend); flapping values and
# keep-out comments read as looks-wrong-but-intentional (fence).
_WRITE_SCAR_TYPES = {"reverts": "deadend", "deleted_components": "deadend",
                     "flapping": "fence", "comments": "fence"}


def _write_slug(title: str) -> str:
    return slugify(title, fallback="signal")


def _write_anchors(repo: Path, section: str, c: dict, tracked: set[str]) -> list[str]:
    """Live tracked paths this candidate can anchor to, empty list means the
    candidate would be an orphan at birth (dead anchors) and must be skipped.
    Reverts carry no path themselves; pull the reverted commit's files."""
    from .harvest import _git as _hgit
    if section == "reverts":
        files = [ln.strip() for ln in
                 _hgit(repo, "show", "--name-only", "--format=", c["commit"]).splitlines()
                 if ln.strip()]
        return [f for f in files if f in tracked][:3]
    from .harvest import _SECTION_TYPES, _candidate_path
    path = _candidate_path(_SECTION_TYPES[section], c)
    return [path] if path in tracked else []


def _write_title(section: str, c: dict) -> str:
    """Only a revert subject is free text. Keys, files, components and
    locations are identifiers and go in unchanged (#402)."""
    if section == "reverts":
        return "Reverted: " + sanitize_signal_text(c["subject"])
    if section == "deleted_components":
        return f"Deleted component: {c['component']}"
    if section == "flapping":
        return f"Flapping value {c['key']} in {c['file']}"
    return "Keep-out comment in " + c["location"].split(":", 1)[0]


def _write_evidence(section: str, c: dict) -> str:
    if section == "reverts":
        return f"commit: {c['commit']}"
    if section == "deleted_components":
        return f"commit: {c['death_commit']}"
    if section == "flapping":
        return f"note: harvest flapping signal {c['sequence']} in {c['file']}"
    return f"note: harvest comment signal at {c['location']}"


def _harvest_write(repo: Path, args) -> int:
    """Render the top-N live-anchored harvest candidates as reviewable
    candidate files in .scars/candidates/ (#136). Drafts only: status
    candidate, low confidence, provenance in the body, the human promotes or
    deletes. Never writes into .scars/ root; never overwrites; skips (and
    reports) candidates whose paths are gone from the tree."""
    from .harvest import _git as _hgit, harvest
    n = args.write
    if n < 1 or n > _WRITE_CAP:
        output.say(output.fmt(
            "harvest --write: N must be 1..{}, mined candidates run ~13% "
            "precision, more drafts than that buries the reviewer",
            _WRITE_CAP))
        return 1
    scars_dir = repo / ".scars"
    if not scars_dir.is_dir():
        output.say(output.fmt("no .scars/ in {}: run `scar init` there first", repo))
        return 1
    # candidates/ is not git-tracked when empty (#370); only a missing .scars/
    # means Scar is not set up. The store is the one owner of the folder.
    cand_dir = ScarStore(root=repo, scars_dir=scars_dir).ensure_candidates_dir()

    result = harvest(repo)
    tracked = set(_hgit(repo, "ls-files").splitlines())
    flat = [(key, c) for key, cands in result.items() for c in cands]
    flat.sort(key=lambda kc: kc[1]["score"], reverse=True)

    today = clock.today()
    written: list[str] = []
    skipped_dead: list[str] = []
    skipped_existing: list[str] = []
    taken = 0  # written + already-present: an existing draft still occupies
    for section, c in flat:  # its top-N slot, else rerun would fall through
        if taken == n:       # to lower-ranked candidates (not idempotent)
            break
        anchors = _write_anchors(repo, section, c, tracked)
        if not anchors:
            skipped_dead.append(c["id"])
            continue
        title = _write_title(section, c)
        name = f"harvest-{_write_slug(title)}.md"
        if (cand_dir / name).exists():
            skipped_existing.append(name)
            taken += 1
            continue
        body = (
            f"Mined by `scar harvest` from git history, UNVERIFIED draft "
            f"(~13% precision expected).\n"
            f"Signal: {_HARVEST_FMT[section](c)}\n\n"
            f"A human must review this: confirm the constraint is real, rewrite "
            f"this body with\nthe actual why, then `scar promote {name}`, or "
            f"delete the file if the signal\nis noise.")
        scar = Scar(type=_WRITE_SCAR_TYPES[section], title=title, severity="low",
                    confidence=0.3, created=today, authors=["scar-harvest"],
                    path_anchors=anchors,
                    evidence=[_write_evidence(section, c)],
                    status="candidate", body=body)
        (cand_dir / name).write_text(scar.to_text(), encoding="utf-8")
        written.append(name)
        taken += 1

    output.say(output.fmt(
        "harvest --write: {} candidate draft(s) -> {}",
        len(written), cand_dir.relative_to(repo) if cand_dir.is_relative_to(repo) else cand_dir))
    for name in written:
        output.say(output.fmt("  {}", name))
    if skipped_dead:
        output.say(output.fmt(
            "  skipped {} candidate(s) with no live tracked path (would be "
            "orphans at birth): {}",
            len(skipped_dead), ', '.join(skipped_dead)))
    if skipped_existing:
        output.say(output.fmt(
            "  skipped {}, file(s) already exist: {}",
            len(skipped_existing), ', '.join(sorted(set(skipped_existing)))))
    if written:
        output.say("  next: review each draft, then `scar promote` it, or delete it")
    return 0


def _cmd_harvest(args) -> int:
    from .harvest import GitError, harvest  # subprocess-heavy; import only when used
    repo = Path(args.repo).resolve()

    try:
        if args.label is not None:
            return _harvest_label(repo, args)

        if args.precision:
            return _harvest_precision(repo, args)

        if args.write is not None:
            return _harvest_write(repo, args)

        result = harvest(repo)
    except GitError as exc:
        # Surface the git failure loudly instead of printing an empty harvest
        # that reads as "nothing to mine" (landmine #1).
        output.say(output.fmt("harvest: {}", exc))
        return 1
    total = sum(len(v) for v in result.values())

    if args.top_k is not None:
        # Cross-section ranking by RAW score, no normalization. The per-type
        # base constants (comment < flapping < deleted < revert) are an
        # intentional precision prior: signal type predicts precision, so a
        # revert outranks a grep hit by design. Normalizing would erase that.
        flat = [(key, c) for key, cands in result.items() for c in cands]
        flat.sort(key=lambda kc: kc[1]["score"], reverse=True)
        top = flat[:args.top_k]

        def plain_top():
            output.say(output.fmt(
                "# Harvest top {}, {} (of {} raw, cross-section by raw score; "
                "curation required, expect ~13% precision)\n",
                len(top), repo.name, total))
            for key, c in top:
                output.say(_harvest_line(key, c))

        output.render(data={"top": [{"section": k, **c} for k, c in top]},
                      tty=lambda: _harvest_top_rich(repo.name, total, top),
                      plain=plain_top)
        return 0

    def plain_all():
        output.say(output.fmt(
            "# Harvest candidates, {} ({} raw; curation required, expect ~13% "
            "precision)\n",
            repo.name, total))
        for key, title, _fmt in _HARVEST_SECTIONS:
            output.say(output.fmt("## {} ({})", title, len(result[key])))
            for c in result[key]:
                output.say(_harvest_line(key, c))
            output.say()

    output.render(data=result, tty=lambda: _harvest_rich(repo.name, total, result),
                  plain=plain_all)
    return 0


def _cmd_agent_doctor(args) -> int:
    from .agent import doctor
    lines = doctor(Path.cwd())

    def plain():
        for line in lines:
            output.say(line)

    output.render(data={"doctor": lines}, tty=lambda: _agent_doctor_rich(lines), plain=plain)
    return 0


def _cmd_agent_skill(args) -> int:
    from .agent import skill
    output.machine(skill())
    return 0


def _cmd_agent_config(args) -> int:
    from .agent import config
    try:
        output.machine(config(args.target))
    except ValueError as exc:
        output.machine(str(exc))
        return 1
    return 0


def _cmd_mcp(args) -> int:
    from .mcp import serve
    return serve()


def _cmd_hook(args) -> int:
    if not _when_hook_runs_as_a_hook(args):
        return _cmd_hook_lifecycle(args)
    if args.kind.startswith("codex-"):
        from .codex import HANDLERS
    else:
        from .hooks import HANDLERS  # hot path: imports nothing beyond library
    from .hooks import run_fail_open
    return run_fail_open(args.kind, HANDLERS[args.kind])


def _cmd_cascade_hook(args) -> int:
    """Windsurf/Cascade entrypoint (#197): Cascade JSON on stdin, exit code
    out. Returns cascade.BLOCK_EXIT to bounce the action once, never 2
    directly; see cascade.py for why the installed command does that mapping."""
    from .cascade import cascade_hook  # hot path: imports nothing beyond library
    from .hooks import run_fail_open
    return run_fail_open("cascade-hook", cascade_hook)


def _detect(kind: str):
    """Which hosts exist here, and which channel already serves each one.
    Pure read: hosts.py never writes and never prompts (#303)."""
    from . import hosts, installer
    home = installer.CLAUDE_DIR.parent
    repo = Path.cwd()
    found = hosts.detect_hosts(home, repo, kind=kind,
                               path_env=os.environ.get("PATH", ""), env=os.environ)
    resolved = hosts.resolve_channels(found, claude_dir=installer.CLAUDE_DIR,
                                      repo=repo, kind=kind)
    return resolved, repo


def _run_hook_installers(names: list[str], repo: Path, dry: bool) -> int:
    """Worst exit code wins: one host failing must not be reported as success."""
    rc = 0
    for name in names:
        output.say(output.fmt("== {}", name))
        rc = max(rc, hosts.run_hook(name, "install", repo, dry))
    return rc


def _lifecycle_flag_guard(args) -> int | None:
    """--all/--runtime exclusivity is argparse's job. The rest fails here, and
    by returning: every command in this CLI returns exit codes and never
    raises to the shell. Shared verbatim by `hook` and `skill` (#303).

    Both --all and --force describe how to install, so on uninstall or status
    they can only be silently ignored. --force overrides the plugin check,
    and the plugin channel is Claude Code's alone, so on any other runtime it
    would claim to override something that does not exist."""
    force = getattr(args, "force", False)
    for flag, given in (("--all", getattr(args, "all", False)), ("--force", force)):
        if given and args.kind != "install":
            output.say(output.fmt("{} applies to install only", flag))
            return 2
    if force and not args.runtime:
        output.say("--force needs --runtime: it overrides the plugin check for one "
              "named runtime, and detection never needs overriding.")
        return 2
    if force:
        from . import hosts
        plugin_hosts = hosts.plugin_runtimes()
        if args.runtime not in plugin_hosts:
            names = ", ".join(plugin_hosts)
            output.say(output.fmt(
                "--force applies to --runtime {} only, the plugin channel "
                "exists for no other host", names))
            return 2
    return None


def _lifecycle_no_runtime(kind: str, args,
                          install_many: Callable[[list[str], Path, bool], int],
                          status_fn: Callable[[], int]) -> int:
    """No --runtime on install/status: look at the machine first, print what
    is there, then either decide-and-install or fall through to the existing
    per-runtime status. Plain print, not Rich, because the non-tty branch of
    a read command must stay unwrapped (scar 0008). `kind` doubles as the
    `hosts.decide` command name, matching the subcommand it is called under
    (`hook`/`skill`)."""
    from . import hosts
    found, repo = _detect(kind)
    output.say(hosts.render_table(found))
    if args.kind == "install":
        decision = hosts.decide(found, interactive=hosts.is_interactive(),
                                all_flag=getattr(args, "all", False),
                                ask=hosts.ask_yes_no, command=kind)
        for line in decision.lines:
            output.say(line)
        if decision.outcome == "needs_choice":
            # Refused to guess among several hosts and wrote nothing: a usage
            # refusal, exit 2 like the flag checks above, never a success.
            return 2
        return install_many(decision.install, repo, args.dry_run)
    output.say()
    return status_fn()


def _plugin_refusal(runtime: str, subject: str, target: str) -> None:
    """The one-line refusal printed when `--runtime <host> install` would
    write over a channel the scar plugin already serves. `subject` reads
    into "{runtime}: {subject} provided by the scar plugin...", so it carries
    its own verb agreement ("hooks are", "the scar-authoring skill is")."""
    output.say(output.fmt(
        "{}: {} provided by the scar plugin (scar@scar); nothing "
        "written. Pass --force to install into {} as well.",
        runtime, subject, target))


def _cmd_hook_lifecycle(args) -> int:
    from .installer import (
        CLAUDE_DIR,
        git_hook_install,
        git_hook_status,
        git_hook_uninstall,
        status,
    )
    dry = args.dry_run
    if (rc := _lifecycle_flag_guard(args)) is not None:
        return rc
    if getattr(args, "git", False):
        repo = Path.cwd()
        return {"install": lambda: git_hook_install(repo, dry=dry),
                "uninstall": lambda: git_hook_uninstall(repo, dry=dry),
                "status": lambda: git_hook_status(repo)}[args.kind]()
    runtime = args.runtime
    if runtime is None and args.kind in ("install", "status"):
        return _lifecycle_no_runtime("hook", args, _run_hook_installers, status)
    # uninstall with no --runtime keeps targeting Claude: removal is out of
    # the detection spec's scope, and widening it silently would rip hooks
    # out of hosts the user never named.
    runtime = runtime or "claude"
    if (args.kind == "install" and not getattr(args, "force", False)
            and hosts.plugin_serves(runtime, CLAUDE_DIR)):
        _plugin_refusal(runtime, "hooks are", "~/.claude/settings.json")
        return 0
    return hosts.run_hook(runtime, args.kind, Path.cwd(), dry)


def _cmd_skill_lifecycle(args) -> int:
    from . import hosts
    from .installer import CLAUDE_DIR, skill_install, skill_status, skill_uninstall
    dry = args.dry_run
    if (rc := _lifecycle_flag_guard(args)) is not None:
        return rc
    runtime = args.runtime
    if runtime is None and args.kind in ("install", "status"):
        def install_many(names: list[str], repo: Path, dry: bool) -> int:
            del repo  # every skill destination is home-scoped
            # Worst exit code wins, same as _run_hook_installers. `|=` agrees
            # with max only while every code is 0 or 1: 1|2 is 3, which is
            # not a code this CLI ever returns.
            rc = 0
            for name in names:
                rc = max(rc, skill_install(name, dry=dry))
            return rc
        return _lifecycle_no_runtime("skill", args, install_many, skill_status)
    # uninstall with no --runtime keeps targeting Claude: removal is out of
    # the detection spec's scope, same rule as `hook`.
    runtime = runtime or "claude"
    if (args.kind == "install" and not getattr(args, "force", False)
            and hosts.plugin_serves(runtime, CLAUDE_DIR)):
        _plugin_refusal(runtime, "the scar-authoring skill is", "~/.claude/skills")
        return 0
    if args.kind == "install":
        # Same detection seam _lifecycle_no_runtime uses via _detect("skill"):
        # a second way to resolve "home" here (e.g. a bare Path.home() call)
        # would ignore whatever a test or a caller has patched onto
        # installer.CLAUDE_DIR, the one fact this branch is supposed to
        # share with the rest of the CLI.
        detected = {h.name for h in _detect("skill")[0] if h.present}
        if runtime not in detected:
            # Refusing beats creating the tree: a directory scar invents is
            # one no host reads, and the failure would be silent.
            output.say(output.fmt("{} not detected on this machine, nothing written", runtime))
            return 1
    return {"install": lambda: skill_install(runtime, dry=dry),
            "uninstall": lambda: skill_uninstall(runtime, dry=dry),
            "status": lambda: skill_status(runtime)}[args.kind]()


def _scar_version() -> str:
    """Installed package version (pyproject is the source of truth via
    release-please). 'unknown' when run from a tree that was never installed."""
    try:
        return _dist_version("scar-cli")
    except PackageNotFoundError:
        return "unknown"


class Channel(enum.Enum):
    """Who a subcommand's output is for, declared once where it is registered
    (#481). HUMAN output goes through scar.output (say / show), which prints
    plain text when stdout is not a terminal. MACHINE output (hook JSON, paste
    blocks, anything a program parses) goes through output.machine and never
    reaches rich (scar 0008)."""

    HUMAN = "human"
    MACHINE = "machine"


def _when_json(args) -> bool:
    return bool(getattr(args, "json", False))


def _when_json_or_review_queue(args) -> bool:
    return _when_json(args) or bool(getattr(args, "review_queue", False))


# The hook kinds a runtime invokes. install / uninstall / status are the ones a
# person runs.
_HOOK_LIFECYCLE_KINDS = ("install", "uninstall", "status")


def _when_hook_runs_as_a_hook(args) -> bool:
    return args.kind not in _HOOK_LIFECYCLE_KINDS


def resolve_channel(args) -> str:
    """The channel this invocation writes to: the declared one, or machine when
    a human command's ``machine_when`` predicate says a flag switched it."""
    channel = args.channel
    when = args.machine_when
    if channel is Channel.MACHINE or (when is not None and when(args)):
        return Channel.MACHINE.value
    return Channel.HUMAN.value


class _SingleRoot(argparse.Action):
    """`--root` once: a second one would silently pick a store for the caller."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error("--root was given more than once; it pins exactly one store")
        setattr(namespace, self.dest, values)


def build_parser() -> argparse.ArgumentParser:
    """Construct the fully-wired argparse parser.

    Subparsers do NOT inherit ``formatter_class`` from their parent, so every
    ``add_parser`` call is routed through ``_add`` to wire RichHelpFormatter in
    one place instead of repeating it per command.
    """

    def _add_reviewer(p) -> None:
        """The one --reviewer flag every lifecycle write takes (#442): promote
        records it as promoted_by, the others stamp it into the note they
        append."""
        p.add_argument("--reviewer", default="",
                       help="who is making this change, recorded in the evidence "
                            "note (default: git config user.name)")

    def _add(subparsers, name, func, *, channel: Channel, machine_when=None,
             root_ok: bool = False, store_hint=None, **kw):
        # set_defaults(func=...) is the dispatch mechanism (#180): keying on
        # args.command let any flag whose dest resolved to "command" shadow
        # the subcommand name and KeyError the dispatch (scar 0014).
        #
        # ``channel`` is required, so a subcommand cannot be registered without
        # saying who its output is for (#481). tests/test_output_channels.py
        # walks every registered subcommand and enforces what follows from it.
        if machine_when is not None and channel is not Channel.HUMAN:
            raise ValueError(f"{name}: machine_when only qualifies a human command")
        p = subparsers.add_parser(name, formatter_class=RichHelpFormatter, **kw)
        #
        # ``root_ok`` says the command answers from the store `_store_for`
        # chooses, so a global `--root` is honored (#535). It defaults to False:
        # a command refuses `--root` until it opts in, because ignoring a
        # global option is the silent wrong answer. ``store_hint`` is the start
        # the command has always searched upward from when it is NOT pinned
        # (the path being checked); it is declared here, with the rest of the
        # command's contract, so no command body chooses a store itself.
        p.set_defaults(func=func, channel=channel, machine_when=machine_when,
                       root_ok=root_ok, store_hint=store_hint)
        return p

    def _group(subparsers, name, **kw):
        """A subcommand that only holds subcommands: it has no output of its own."""
        p = subparsers.add_parser(name, formatter_class=RichHelpFormatter, **kw)
        # Unreachable while its subparsers are required; stays so every
        # registered subcommand dispatches via func (#180) and fails loudly.
        p.set_defaults(func=lambda args, _p=p: _p.error("a subcommand is required"))
        return p

    parser = argparse.ArgumentParser(prog="scar",
                                     description="pin what went wrong to the code it went wrong in",
                                     formatter_class=RichHelpFormatter)
    # argparse's version action prints and exits during optional parsing, before
    # the required-subcommand check below, so `scar --version` needs no command.
    parser.add_argument("--version", action="version", version=f"scar {_scar_version()}")
    # Only before the subcommand (like `git -C`): argparse rejects it anywhere
    # else with exit 2, so a misplaced --root is never silently dropped.
    parser.add_argument("--root", metavar="DIR", default=None, action=_SingleRoot,
                        help="answer from exactly DIR/.scars: never searched for, "
                             "never the cwd, and a path outside DIR is refused "
                             "(commands that cannot honor it exit 2)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = _add(sub, "init", _cmd_init, channel=Channel.HUMAN, help="create .scars/ layout in the current repo")
    p.add_argument("--no-seed", action="store_true",
                   help="skip the worked-example candidate seeded on fresh init")
    p = _add(sub, "lint", _cmd_lint, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json_or_review_queue, help="validate every scar and candidate")
    p.add_argument("--fail-orphans", action="store_true",
                   help="exit non-zero when any scar is orphan-detected")
    p.add_argument("--allow-unchecked-symbols", action="store_true",
                   help="with --fail-orphans or --fail-partial-rot: do not fail "
                        "when symbol anchors could not be checked because the "
                        "[symbols] extra is missing (they are counted as live)")
    p.add_argument("--fail-partial-rot", action="store_true",
                   help="exit non-zero when any scar has a dead anchor among live "
                        "ones (passes when git is unavailable, like --fail-orphans)")
    p.add_argument("--fail-firing-review", action="store_true",
                   help="exit non-zero when any scar has crossed its "
                        "review_after_firings threshold")
    p.add_argument("--verify-promotion", action="store_true",
                   help="report each active scar's promotion act state via the "
                        "presence verifier (reported only, never changes the exit code)")
    fmt = p.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    fmt.add_argument("--review-queue", action="store_true",
                     help="print a markdown checklist of scars needing a human "
                          "(CI-usable signals only); empty output when none")
    p = _add(sub, "status", _cmd_status, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json, help="counts, titles, broken-file warnings")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    p = _add(sub, "promote", _cmd_promote, root_ok=True, channel=Channel.HUMAN, help="review a candidate into an active scar")
    p.add_argument("candidate", nargs="+",
                   help="candidate filename (or unique substring); several are "
                        "validated together and promoted all-or-nothing")
    p.add_argument("--reviewer", default="",
                   help="who vouches for this scar, recorded as promoted_by "
                        "(default: git config user.name)")
    p.add_argument("--yes", action="store_true",
                   help="apply amendments without asking; the diff is still printed. "
                        "New scars never ask")

    p = _add(sub, "amend", _cmd_amend, root_ok=True, channel=Channel.HUMAN,
             help="draft an amendment to an active scar as a candidate")
    p.add_argument("id", type=int, help="id of the active or challenged scar to amend")

    p = _add(sub, "resign", _cmd_resign, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json,
             help="sign an active scar's record again (one touch)")
    p.add_argument("--id", type=int, required=True, help="id of the active scar to sign")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    p = _add(sub, "check", _cmd_check, channel=Channel.HUMAN, root_ok=True, store_hint=_hint_check, machine_when=_when_json, help="scars anchored to a path (CI gate with --exit-code)")
    p.add_argument("path", nargs="*", default=[], help="path(s) to check")
    p.add_argument("--content", default="", help="new code to test pattern anchors against")
    p.add_argument("--diff", help="unified diff text, or path to a diff file, gates on "
                                  "the union of changed files, like `inject --diff`")
    p.add_argument("--top-k", type=int, default=None,
                   help="most scars to report (default 10; with --overlap, all)")
    p.add_argument("--overlap", action="store_true",
                   help="treat each path as a directory query: also match scars "
                        "anchored inside it (path anchors only widen, nothing is lost)")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.add_argument("--exit-code", action="store_true",
                   help="exit 1 if any scar fires on the checked path(s)/diff, or any "
                        "violation tripped (CI gate); default is always 0 (back-compat)")
    p.add_argument("--fail-violations", action="store_true",
                   help="with --diff, exit 1 only if a violation pattern tripped on the "
                        "diff, not on a path match alone (CI gate, #521); --exit-code "
                        "keeps its own, wider meaning")

    p = _add(sub, "sweep", _cmd_sweep, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json,
             help="run every armed violation over the tracked tree (read-only, writes no firing rows)")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.add_argument("--exit-code", action="store_true",
                   help="exit 1 if the sweep finds any hit (CI gate); default is always 0")

    p = _add(sub, "why", _cmd_why, channel=Channel.HUMAN, root_ok=True,
             store_hint=lambda a: Path(a.path).resolve(), machine_when=_when_json, help="history of pain for a path (any status)")
    p.add_argument("path")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    p = _add(sub, "stats", _cmd_stats, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json, help="firing counts from the precheck hook's firing log")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.add_argument("--prereg-file", metavar="PATH",
                   help="compare this study plan's SHA-256 with the fingerprints "
                        "recorded for each experiment in the JSON holdout report")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--all-repos", action="store_true",
                       help="show the whole machine-global log grouped per repo "
                            "(default: only the current repo's records)")
    scope.add_argument("--repo", action="append", metavar="PATH",
                       help="restrict to this repository's records; repeat to "
                            "pool a set. Records are filtered before any "
                            "metric, and rates are computed from pooled counts, "
                            "never averaged")
    p.add_argument("--since", metavar="WHEN",
                   help="only records at or after this ISO date/datetime "
                        "(a bare date means 00:00:00 that day)")
    p.add_argument("--until", metavar="WHEN",
                   help="only records at or before this ISO date/datetime "
                        "(a bare date means the END of that day, so the day is "
                        "included)")

    p = _add(sub, "gc", _cmd_gc, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json, help="clean machine state (markers, firing log); "
                             "report .scars/ hygiene (never touches .scars/)")
    p.add_argument("--days", type=int, default=7,
                   help="delete drafted-* markers older than this many days (default 7)")
    p.add_argument("--max-firings", type=int, default=10000,
                   help="truncate firing-log.jsonl to the newest N entries (default 10000); "
                        "per-scar counts of the trimmed rows are kept, per-edit "
                        "detail is not (rows trimmed by older versions are gone)")
    p.add_argument("--dry-run", action="store_true",
                   help="report what would be removed/truncated; change nothing")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    p = _add(sub, "challenge", _cmd_challenge, root_ok=True, channel=Channel.HUMAN, help="dispute a scar (still fires, marked challenged)")
    p.add_argument("id", type=int)
    p.add_argument("--reason", required=True, help="why the scar may no longer hold")
    _add_reviewer(p)

    p = _add(sub, "reactivate", _cmd_reactivate, root_ok=True, channel=Channel.HUMAN,
             help="return a challenged or orphaned scar to active (fires again)")
    p.add_argument("id", type=int)
    p.add_argument("--reason", required=True,
                   help="why the scar holds again (e.g. challenge resolved, anchors back)")
    _add_reviewer(p)

    p = _add(sub, "archive", _cmd_archive, root_ok=True, channel=Channel.HUMAN, help="retire a scar or a candidate (never fires; history kept)")
    p.add_argument("id", help="scar id, or a candidate file/name to archive in place")
    p.add_argument("--reason", required=True, help="why it is retired (e.g. expiry condition met)")
    _add_reviewer(p)

    p = _add(sub, "orphan", _cmd_orphan, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json, help="list scars whose anchors all went dead")
    p.add_argument("--apply", action="store_true",
                   help="persist status: orphaned (records who ran it; advisory, "
                        "only a signed scar needs a presence touch)")
    _add_reviewer(p)
    p.add_argument("--id", type=int, default=None,
                   help="with --apply: the detected scar id to persist")
    p.add_argument("--reason", default="anchors no longer resolve",
                   help="with --apply: why it is being orphaned (recorded in the note)")
    p.add_argument("--fix-renames", action="store_true",
                   help="rewrite dead path anchors to their unambiguous, currently-"
                        "tracked git rename target (surgical single-line edit; "
                        "explicit opt-in, never the default, #109)")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON (list, --apply and --fix-renames; a refusal "
                        "is {\"error\": ...})")

    p = _add(sub, "reanchor", _cmd_reanchor, root_ok=True, channel=Channel.HUMAN, machine_when=_when_json, help="propose new anchors for orphaned/partial-rot scars (#111)")
    p.add_argument("--id", type=int, default=None,
                   help="with --apply: the scar id whose eligible anchors to rewrite")
    p.add_argument("--apply", action="store_true",
                   help="rewrite ONE scar's single-high-confidence dead anchors "
                        "(records who ran it; never flips status)")
    _add_reviewer(p)
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON (list and --apply; a refusal is "
                        "{\"error\": ...})")

    p = _add(sub, "harvest", _cmd_harvest, channel=Channel.HUMAN, help="mine git history for candidate scars")
    p.add_argument("repo", nargs="?", default=".")
    p.add_argument("--top-k", type=int, default=None,
                   help="show the N highest-scoring candidates across all sections "
                        "(raw score, no cross-type normalization)")
    p.add_argument("--write", type=int, default=None, metavar="N",
                   help=f"write the top-N live-anchored candidates as reviewable "
                        f"draft files in .scars/candidates/ (max {_WRITE_CAP}; "
                        f"never overwrites, human promotes or deletes)")
    p.add_argument("--label", nargs=2, metavar=("ID", "LABEL"), default=None,
                   help="record a curation judgement: <id> keep|discard "
                        "(appends one line to .scars/harvest-labels.jsonl)")
    p.add_argument("--note", default="", help="with --label: free-text rationale")
    p.add_argument("--precision", action="store_true",
                   help="report precision@N of the ranking against labels.jsonl "
                        "(base rate + lift = does ranking beat no-ranking)")
    p.add_argument("--at", default=None,
                   help="with --precision: comma-separated N values (default 5,10,20)")

    p = _add(sub, "draft-check", _cmd_draft_check, channel=Channel.HUMAN, machine_when=_when_json, help="git-native abandonment nudge, universal "
                                      "authoring trigger for any runtime (#117)")
    p.add_argument("--from-hook", action="store_true",
                   help="invoked by the post-commit git hook; adds a 1h throttle "
                        "per repo so commit-heavy sessions aren't nagged")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    p = _add(sub, "hook", _cmd_hook, channel=Channel.HUMAN, machine_when=_when_hook_runs_as_a_hook, help="install, remove, inspect, or run agent hooks "
                                  "(Claude Code by default; --runtime codex|windsurf, "
                                  "--git)")
    p.add_argument("kind", choices=["install", "uninstall", "status",
                                    "precheck", "precheck-command", "posttool",
                                    "session-notice", "stop-drafter",
                                    "codex-pretool", "codex-posttool",
                                    "codex-session-notice"])
    p.add_argument("--dry-run", action="store_true",
                   help="show lifecycle changes without writing settings")
    # One invocation, one target: --git writes .git/hooks/post-commit,
    # --runtime windsurf writes .windsurf/hooks.json, --all writes to every
    # unserved host detection finds, and no flag at all means detect and ask.
    # Passing two can only mean one is ignored.
    target = p.add_mutually_exclusive_group()
    target.add_argument("--git", action="store_true",
                        help="with install/uninstall/status: target this repo's "
                             ".git/hooks/post-commit trigger for `scar draft-check` "
                             "(#117) instead of Claude Code's settings.json")
    target.add_argument("--runtime", choices=list(hosts.hook_runtimes()),
                        default=None,
                        help="with install/uninstall/status: which runtime to wire. "
                             "Omitted: detect installed hosts and ask (install), or "
                             "show every host's channel (status); uninstall still "
                             "targets claude. "
                             "codex writes ~/.codex/hooks.json, shared with other "
                             "tools, so merged, and inactive until you trust the "
                             "entries in Codex's `/hooks` (#246); "
                             "windsurf writes this repo's committed "
                             ".windsurf/hooks.json (Cascade block-once, #197); "
                             "claude writes ~/.claude/settings.json")
    target.add_argument("--all", action="store_true",
                        help="with install: wire every detected, unserved host "
                             "without asking. A target like the other two, so "
                             "argparse rejects it next to --runtime or --git "
                             "rather than letting one be silently ignored")
    p.add_argument("--force", action="store_true",
                   help="with --runtime claude: install into the settings file even "
                        "though the scar plugin already serves that host")

    _add(sub, "cascade-hook", _cmd_cascade_hook, channel=Channel.MACHINE,
         help="run the Windsurf/Cascade hook adapter (stdin JSON; installed by "
              "`scar hook install --runtime windsurf`, not run by hand)")

    from . import installer

    p = _add(sub, "skill", _cmd_skill_lifecycle, channel=Channel.HUMAN, help="install, remove, or inspect the scar-authoring skill")
    p.add_argument("kind", choices=["install", "uninstall", "status"])
    p.add_argument("--dry-run", action="store_true",
                   help="show changes without writing to the host's skills directory")
    # One invocation, one target: --runtime names any host in the destination
    # registry (installer.SKILL_HOSTS), --all writes to every unserved host
    # detection finds, and no flag at all means detect and ask.
    target = p.add_mutually_exclusive_group()
    target.add_argument("--runtime", choices=list(installer.SKILL_HOSTS), default=None,
                        help="with install/uninstall/status: which host to wire. "
                             "Omitted: detect installed hosts and ask (install), "
                             "or show every host's channel (status)")
    target.add_argument("--all", action="store_true",
                        help="with install: wire every detected, unserved host "
                             "without asking. A target like --runtime, so "
                             "argparse rejects it next to --runtime rather than "
                             "letting one be silently ignored")
    p.add_argument("--force", action="store_true",
                   help="with --runtime claude: install even though the scar plugin "
                        "already ships the skill")

    _add(sub, "mcp", _cmd_mcp, channel=Channel.MACHINE, help="run the Scar MCP stdio server")

    p = _group(sub, "agent", help="agent integration helpers")
    agent_sub = p.add_subparsers(dest="agent_command", required=True)
    _add(agent_sub, "doctor", _cmd_agent_doctor, channel=Channel.HUMAN,
         help="show local agent integration readiness")
    cfg = _add(agent_sub, "config", _cmd_agent_config, channel=Channel.MACHINE,
               help="print config for an agent runtime")
    cfg.add_argument("target", choices=["codex", "cursor", "opencode", "windsurf"])
    _add(agent_sub, "skill", _cmd_agent_skill, channel=Channel.MACHINE,
         help="print the scar-authoring skill body")

    p = _add(sub, "brief", _cmd_brief, channel=Channel.MACHINE, root_ok=True, help="paste-ready scar block for sub-agent launch "
                                "prompts (#176), plain text, byte-capped")
    p.add_argument("--compact", action="store_true", default=True,
                   help="compact one-line-per-scar format (the only mode today)")
    p.add_argument("--paths", nargs="*", default=[],
                   help="filter to scars whose anchors overlap these paths; "
                        "command-anchored scars are always included")
    p.add_argument("--max-chars", type=int, default=2000,
                   help="byte budget for the block (default 2000); omissions "
                        "are reported, never silent")

    p = _add(sub, "inject", _cmd_inject, channel=Channel.MACHINE, root_ok=True,
             store_hint=lambda a: Path(a.path).resolve() if a.path else None, help="machine mode for hooks: JSON or silence")
    p.add_argument("--path")
    # dest kept off "command" for clarity; dispatch no longer keys on
    # args.command (set_defaults(func=...), #180, archived scar 0014).
    p.add_argument("--command", dest="shell_command",
                   help="shell command about to execute, fires "
                        "command-anchored scars (#175)")
    p.add_argument("--content", default="")
    p.add_argument("--diff", help="unified diff text, or path to a diff file")
    p.add_argument("--top-k", type=int, default=3)
    p.add_argument("--hook-event", default="PreToolUse")

    return parser


def _state_link_notice(args) -> None:
    """Say once, on stderr, that Scar could not use ~/.scar/state and what to do
    (#538). Human commands only: a hook or any machine command keeps stdout and
    stderr clean, and never pays for the check."""
    if output.bound() != Channel.HUMAN.value or getattr(args, "from_hook", False):
        return
    from . import state
    text = state.notice()
    if text:
        output.diagnostic(text)


def main(argv: list[str] | None = None) -> int:
    """The entry point. A command whose reader of stdout leaves early
    (``| head``) ends here, quietly, whichever command it is (#551)."""
    return output.run_until_reader_leaves(lambda: _dispatch(argv))


def _dispatch(argv: list[str] | None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # A global option a command cannot honor is refused, never ignored: the
    # answer would come from a different store than the caller pinned (#535).
    if args.root is not None and not getattr(args, "root_ok", False):
        parser.error(f"--root is not supported by `scar {args.command}`")
    # Dispatch via the subparser's set_defaults(func=...), never via
    # args.command, which any same-dest flag could shadow (#180, scar 0014).
    output.bind(resolve_channel(args))
    try:
        _state_link_notice(args)
        return args.func(args)
    except RootRefused as exc:
        # The one place a bad --root becomes a refusal, whichever command
        # reached it: never a traceback, never another store (#535).
        if args.channel is Channel.MACHINE:  # stdout is a prompt block or hook JSON
            print(str(exc), file=sys.stderr)
            return 1
        return _refuse(args, str(exc))
    finally:
        output.bind(None)


if __name__ == "__main__":
    sys.exit(main())
