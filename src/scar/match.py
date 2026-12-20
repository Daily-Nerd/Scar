"""Anchor matching and injection ranking.

Scoring: anchor_strength x severity_weight x confidence.
Anchor strengths, content-pattern hit (2.5, a dead end re-appearing in new
code is the strongest signal) > path prefix (2.0) > pattern on the path (1.5).
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from .lint import _is_redos_prone
from .model import Scar
from .store import ScarStore
from .violation_evidence import summarize_match

SEVERITY_WEIGHT = {"low": 1, "medium": 2, "high": 3, "critical": 4}
DEFAULT_TOP_K = 3

# Cap the text one anchor regex may scan before search(). A valid-but-
# pathological anchor like (a+)+$ backtracks catastrophically and never returns
# on adversarial input; lint rejects those at the gate (lint._is_redos_prone),
# but this cap is belt-and-suspenders so an accidental/huge input can never blow
# up the read hot path, _anchor_signal runs against unbounded new_content, and
# orphan detection scans whole file bodies. 64 KiB comfortably fits real file
# paths and added-diff excerpts while bounding worst-case backtracking work; a
# few extra bytes of content are never worth a hung hook.
MAX_ANCHOR_SCAN = 64 * 1024


@dataclass(frozen=True)
class MatchCensus:
    """What matched an edit BEFORE the fatigue budget truncated it (#286).

    `count` on a firing row is min(matched, top_k), so co-fires per edit have
    been capped at DEFAULT_TOP_K in the log for as long as the cap existed.
    This is taken from _match_target's full ranked list, and the split is the
    same one _select_top uses to tier the budget: `content` matched the edit
    itself (act-proof), `path_only` matched nothing but the file's location.
    `content + path_only == total` always."""
    total: int
    content: int
    path_only: int

    def to_dict(self) -> dict:
        return {"total": self.total, "content": self.content,
                "path_only": self.path_only}


def census_of(ranked: list["ScarMatch"]) -> MatchCensus:
    content = sum(1 for m in ranked if has_content_signal(m))
    return MatchCensus(total=len(ranked), content=content,
                       path_only=len(ranked) - content)


@dataclass(frozen=True)
class ScarMatch:
    scar: Scar
    source: Path
    rank: float
    anchor_strength: float
    matched_by: tuple[str, ...]
    path: str

    def to_dict(self) -> dict:
        # copy the whole Scar so a future model field can never silently
        # vanish from MCP responses (guarded by a fields() test)
        d = dict(self.scar.__dict__)
        d["anchors"] = {"paths": d.pop("path_anchors"),
                        "patterns": d.pop("pattern_anchors"),
                        "symbols": d.pop("symbol_anchors"),
                        "commands": d.pop("command_anchors")}
        d.update(matched_by=list(self.matched_by),
                 anchor_strength=self.anchor_strength,
                 rank=self.rank, path=self.path, source=str(self.source))
        return d


# Signal types that prove the ACT is related to the scar (not merely the
# file): a pattern hit inside the new content, a symbol the file defines AND
# the edited text names, or a command anchor matching the command about to
# run. Path-prefix, pattern-on-path, and symbol_file (the file defines the
# symbol, the edit does not mention it) only prove file proximity: they
# render as one-line hints, not full bodies (precision engine).
CONTENT_SIGNALS = frozenset({"content_pattern", "symbol", "command"})


def anchor_fingerprint(scar: Scar) -> str:
    """12 hex of sha256 over a scar's canonical anchors (#536): every anchor
    kind, each list sorted, so reordering keeps the identity and any real edit
    changes it. Candidate activity is keyed on it, so narrowing an anchor
    starts a fresh count instead of inheriting urgency from the old one."""
    canon = {"path": sorted(scar.path_anchors), "pattern": sorted(scar.pattern_anchors),
             "symbol": sorted(scar.symbol_anchors), "command": sorted(scar.command_anchors)}
    blob = json.dumps(canon, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


# Below ~20 tracked files a single file already exceeds 5%, so a coverage share
# is quantization noise, not a breadth signal: not measured, not zero.
BREADTH_MIN_TRACKED = 20
# Lint warns when one anchor covers at least this share of tracked files (#189).
BROAD_SHARE = 0.25


class Breadth(NamedTuple):
    """How much of the tracked tree one path or pattern anchor covers."""
    anchor: str
    kind: str            # "path" or "pattern"
    covered: int
    tracked: int
    share: float


def anchor_breadth(scar: Scar, ctx, self_rel: str) -> list[Breadth] | None:
    """Coverage of each path and pattern anchor of `scar` over the tracked
    files (#189), the ONE measure lint (firing scars and pending candidates),
    status and the review queue share. None, never [], when it cannot be
    measured: no repo context or fewer than BREADTH_MIN_TRACKED tracked files.
    A pattern anchor that may not run (not _runnable_anchor) is skipped on its
    own, never taking the scar's other anchors with it. A path anchor counts every tracked file it matches. A pattern is
    matched against the path AND the whole content (limit=None, as orphan
    detection does), excluding the scar's own file so it cannot vouch for
    itself."""
    if ctx is None or len(ctx.tracked_paths) < BREADTH_MIN_TRACKED:
        return None
    n = len(ctx.tracked_paths)
    out: list[Breadth] = []
    for anchor in scar.path_anchors:
        covered = sum(1 for p in ctx.tracked_paths if _path_anchor_matches(anchor, p))
        out.append(Breadth(anchor, "path", covered, n, covered / n))
    for pattern in scar.pattern_anchors:
        if not _runnable_anchor(pattern):
            # A pending candidate is unvetted: a regex that may not run must
            # not be swept over whole file bodies any more than over an edit
            # (landmine #11). Only that anchor is skipped; the scar's other
            # anchors are still measured.
            continue
        covered = sum(
            1 for p in ctx.tracked_paths
            if p != self_rel and (
                _pattern_anchor_matches(pattern, p)
                or (ctx.file_contents.get(p) and _pattern_anchor_matches(
                    pattern, ctx.file_contents[p], limit=None))))
        out.append(Breadth(pattern, "pattern", covered, n, covered / n))
    return out


def has_content_signal(match: ScarMatch) -> bool:
    """True iff the match carries an edit-content signal, full-body tier."""
    return bool(CONTENT_SIGNALS.intersection(match.matched_by))


def _path_anchor_matches(anchor: str, rel_path: str) -> bool:
    """One path anchor vs one path: prefix match. THE shared rule, orphan
    detection imports this so detection and injection can never disagree."""
    return rel_path.startswith(anchor.rstrip("/"))


def _path_anchor_overlaps(anchor: str, rel_path: str) -> bool:
    """The directory-query rule behind `check --overlap` and `brief`: the
    anchor covers the path (`_path_anchor_matches`), or the path is a
    directory that covers the anchor. `.` or empty covers every anchor. The
    descendant direction needs a `/` boundary (`srcx/a.py` is not inside
    `src`); the ancestor direction inherits the prefix rule above as is."""
    rel = rel_path.rstrip("/")
    return (_path_anchor_matches(anchor, rel_path) or rel in ("", ".")
            or anchor.startswith(rel + "/"))


@functools.lru_cache(maxsize=1024)
def _compile_anchor(pattern: str) -> re.Pattern[str] | None:
    """The compiled, case-insensitive form of one pattern anchor, or None when
    the regex is invalid. One compile per pattern, not one per file scanned
    (#529). The cache is in-process memory only; nothing is written anywhere."""
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None


def runnable_scar(scar: Scar) -> bool:
    """May every regex this scar carries run against real input? The ONE
    owner of that rule: each pattern and command anchor must compile through
    ``_compile_anchor`` (same flags the matcher uses) and not be one lint
    rejects as ReDoS-prone. The hot path matches only linted active scars;
    a pending candidate is an unvetted local file, so anything measuring it
    must ask here first (landmine #11, #536)."""
    return all(_runnable_anchor(p) for p in (*scar.pattern_anchors, *scar.command_anchors))


@functools.lru_cache(maxsize=1024)
def _runnable_anchor(pattern: str) -> bool:
    return _compile_anchor(pattern) is not None and not _is_redos_prone(pattern)


def shadow_match_target(shadow: list, root: Path, rel_path: str,
                        new_content: str) -> list[ScarMatch]:
    """``_match_target`` over pending candidates, the same matcher an active
    scar gets, minus any candidate with an unrunnable regex. No top-k: any
    match is counted."""
    return _match_target([(p, s) for p, s in shadow if runnable_scar(s)],
                         root, rel_path, new_content)


def shadow_match_command(store: ScarStore, command: str, shadow: list) -> list[ScarMatch]:
    """``_rank_command`` over pending candidates, runnable ones only."""
    return _rank_command(store, command, [(p, s) for p, s in shadow if runnable_scar(s)])


def _pattern_anchor_matches(pattern: str, text: str,
                            limit: int | None = MAX_ANCHOR_SCAN) -> bool:
    """One pattern anchor vs one text (path OR content): case-insensitive
    regex search. Invalid regex -> False (lint's job; never crash the read
    path). THE shared rule, orphan detection imports this too.

    *limit* caps how much of *text* is scanned; ``None`` scans all of it.
    The default is the read hot path's bound and must stay that way. Offline
    callers (liveness/orphan detection) pass ``None``: their input is a
    known-size file already capped at MAX_CONTENT_BYTES, they are not on the
    latency budget, and a bound there does not protect anything, it just
    reports live anchors as dead once a file grows past it (#259)."""
    rx = _compile_anchor(pattern)
    if rx is None:
        return False
    # Cap scan length before search(), see MAX_ANCHOR_SCAN. This bounds the
    # HUGE-input case only; it does NOT stop catastrophic backtracking, which a
    # pathological anchor like (a+)+$ hits on ~30 chars, well under the cap. The
    # real ReDoS defense is the promote/CI gate: lint._is_redos_prone() errors on
    # nested-quantifier anchors, and the hot path only matches active (merged,
    # CI-linted) scars, so a pathological pattern can't reach here via the normal
    # workflow. Residual risk: a pattern hand-authored into a LOCAL .scars/ that
    # never hit CI can still backtrack here. Bounding arbitrary regex at runtime
    # needs a killable subprocess or a timeout-capable engine, both rejected to
    # keep this hot path stdlib-only and under the hook latency budget. See #88.
    return bool(rx.search(text if limit is None else text[:limit]))


def _read_source(abs_path: str, *, before_edit: bool = False) -> str | None:
    """A missing destination has empty prior text. A failed read, including
    disappearance after stat, cannot establish that. Symbols need the full
    source, but an edit only needs a fresh, bounded sample (#561)."""
    try:
        info = os.stat(abs_path)
    except FileNotFoundError:
        return "" if before_edit else None
    except OSError:
        return None
    if not before_edit:
        return _read_source_cached(abs_path, info.st_mtime_ns)
    if not stat.S_ISREG(info.st_mode):
        return None
    try:
        # Preserve CRLF. The decoder may read ahead, so reject bad bytes
        # only if they occur inside the returned sample.
        with Path(abs_path).open(encoding="utf-8", newline="", errors="surrogateescape") as stream:
            sample = stream.read(MAX_ANCHOR_SCAN)
        sample.encode("utf-8")  # strict validation of the sampled characters
        return sample
    except (OSError, UnicodeError):
        return None


@functools.lru_cache(maxsize=256)
def _read_source_cached(abs_path: str, mtime: int) -> str | None:
    try:
        return Path(abs_path).read_text(encoding="utf8")
    except (OSError, UnicodeDecodeError):
        return None


def _symbol_anchor_hits(anchors: tuple[str, ...] | list[str], rel_path: str,
                        root: Path, new_content: str) -> str | None:
    """How a symbol anchor relates to an edit of root/rel_path: "symbol" when
    the file defines it AND the edited text names it as a whole word,
    "symbol_file" when the file defines it but the edit never mentions it,
    None otherwise. The hook sees only the new text, no line numbers, so a
    name mention is the strongest act-proof available; a definition in the
    file alone proves proximity, nothing more. Reads the file at most once
    per (path, mtime) via lru_cache and parses it once. Degrades to None when
    the extra is absent."""
    from . import symbols
    if not symbols.symbols_available():
        return None
    source = _read_source(str((root / rel_path).resolve()))
    if source is None:
        return None
    resolved = symbols.resolved_anchors(anchors, rel_path, source)
    if not resolved:
        return None
    for anchor in resolved:
        name = symbols.anchor_name(anchor)
        if new_content and re.search(r"\b" + re.escape(name) + r"\b",
                                     new_content[:MAX_ANCHOR_SCAN]):
            return "symbol"
    return "symbol_file"


def _anchor_signal(scar: Scar, rel_path: str, new_content: str,
                   root: Path | None = None,
                   overlap: bool = False) -> tuple[float, tuple[str, ...]]:
    score = 0.0
    matched: list[str] = []
    covers = _path_anchor_overlaps if overlap else _path_anchor_matches
    for p in scar.path_anchors:
        if covers(p, rel_path):
            score = max(score, 2.0)
            matched.append("path")
    if root is not None and scar.symbol_anchors:
        kind = _symbol_anchor_hits(scar.symbol_anchors, rel_path, root,
                                   new_content)
        if kind is not None:
            score = max(score, 2.25 if kind == "symbol" else 2.0)
            matched.append(kind)
    for pat in scar.pattern_anchors:
        if _pattern_anchor_matches(pat, rel_path):
            score = max(score, 1.5)
            matched.append("path_pattern")
        if new_content and _pattern_anchor_matches(pat, new_content):
            score = max(score, 2.5)
            matched.append("content_pattern")
    return score, tuple(dict.fromkeys(matched))


def _select_top(matches: list["ScarMatch"], top_k: int) -> list["ScarMatch"]:
    """Tier BEFORE truncating (#185): the fatigue budget's slots go to
    act-proof (content-signal) matches first, then fill with path-proximity
    matches. Without this, a content-signal match ranked below top_k by
    louder path-only scars is deleted outright instead of the path-only
    match being demoted to a one-liner, the opposite of the precision
    engine's contract. Order within each tier stays rank-descending."""
    content = [m for m in matches if has_content_signal(m)]
    proximity = [m for m in matches if not has_content_signal(m)]
    return (content + proximity)[:top_k]


def _match_target(firing: list, root: Path, rel_path: str,
                  new_content: str, overlap: bool = False) -> list[ScarMatch]:
    """Rank one target against an already-loaded firing set (no disk I/O)."""
    ranked: list[ScarMatch] = []
    for source, scar in firing:
        strength, matched_by = _anchor_signal(scar, rel_path, new_content, root,
                                              overlap)
        if strength > 0:
            rank = strength * SEVERITY_WEIGHT.get(scar.severity, 2) * scar.confidence
            ranked.append(ScarMatch(scar=scar, source=source.relative_to(root),
                                    rank=rank, anchor_strength=strength,
                                    matched_by=matched_by, path=rel_path))
    ranked.sort(key=lambda m: -m.rank)
    return ranked


def _dedup_key(match: ScarMatch) -> str:
    # The source file, not the id: one scar is one file, and two files can
    # carry the same id (two branches each promoted a candidate). Keying on the
    # id would collapse two different scars and drop the lower-ranked one.
    return match.source.as_posix()


def merge_best_matches(match_lists: list[list[ScarMatch]],
                       top_k: int = DEFAULT_TOP_K) -> list[ScarMatch]:
    """Dedup matches across targets, keeping each scar's best rank."""
    best: dict[str, ScarMatch] = {}
    for matches in match_lists:
        for match in matches:
            key = _dedup_key(match)
            if key not in best or match.rank > best[key].rank:
                best[key] = match
    return _select_top(sorted(best.values(), key=lambda m: -m.rank), top_k)


def rank_and_census_for_edit(store: ScarStore, target: Path, new_content: str,
                             top_k: int = DEFAULT_TOP_K,
                             firing: list | None = None,
                             ) -> tuple[list[ScarMatch], MatchCensus | None]:
    """rank_matches_for_edit plus the pre-truncation census (#286). The census
    is None, not zeros, when the target is outside the store: zeros would
    claim an edit was observed and matched nothing."""
    try:
        rel_path = str(Path(target).resolve().relative_to(store.root))
    except ValueError:
        return [], None
    if firing is None:
        firing = store.firing()
    ranked = _match_target(firing, store.root, rel_path, new_content)
    return _select_top(ranked, top_k), census_of(ranked)


def rank_matches_for_edit(store: ScarStore, target: Path, new_content: str,
                          top_k: int = DEFAULT_TOP_K,
                          firing: list | None = None) -> list[ScarMatch]:
    """Top-k firing scar matches relevant to editing `target`. Pass `firing`
    when the caller already holds a store.scan() result (#186), the hook hot
    path must not trigger a second directory parse."""
    return rank_and_census_for_edit(store, target, new_content, top_k, firing)[0]


def rank_and_census_for_command(store: ScarStore, command: str,
                                top_k: int = DEFAULT_TOP_K,
                                firing: list | None = None,
                                ) -> tuple[list[ScarMatch], MatchCensus]:
    """rank_matches_for_command plus the pre-truncation census (#286). Every
    command hit is content-signal, so path_only is 0 by construction."""
    ranked = _rank_command(store, command, firing)
    return ranked[:top_k], census_of(ranked)


def rank_matches_for_command(store: ScarStore, command: str,
                             top_k: int = DEFAULT_TOP_K,
                             firing: list | None = None) -> list[ScarMatch]:
    """Top-k firing scars whose command anchors match a shell command about
    to execute (#175). Command anchors are matched ONLY here, never against
    edit paths or content, and a hit is act-proof (full-body tier), because
    the command IS the mistake the scar warns about."""
    return _rank_command(store, command, firing)[:top_k]


def _rank_command(store: ScarStore, command: str,
                  firing: list | None) -> list[ScarMatch]:
    ranked: list[ScarMatch] = []
    if firing is None:
        firing = store.firing()
    for source, scar in firing:
        if not scar.command_anchors:
            continue
        if not any(_pattern_anchor_matches(c, command) for c in scar.command_anchors):
            continue
        rank = 2.5 * SEVERITY_WEIGHT.get(scar.severity, 2) * scar.confidence
        ranked.append(ScarMatch(scar=scar, source=source.relative_to(store.root),
                                rank=rank, anchor_strength=2.5,
                                matched_by=("command",), path=command))
    ranked.sort(key=lambda m: -m.rank)
    return ranked


def rank_census_and_total_for_targets(store: ScarStore,
                                      targets: list[tuple[Path | str, str]],
                                      top_k: int = DEFAULT_TOP_K,
                                      firing: list | None = None,
                                      overlap: bool = False,
                                      ) -> tuple[list[ScarMatch],
                                                 dict[str, MatchCensus], int]:
    """rank_and_census_for_targets plus the number of DISTINCT scars that
    matched any target before the cut (#321). The per-target census cannot give
    that: summing it counts one scar once per file, so a header built from it
    would overstate. The key is the same one merge_best_matches dedups on."""
    if firing is None:
        firing = store.firing()
    lists = []
    census: dict[str, MatchCensus] = {}
    distinct: set[str] = set()
    for target, new_content in targets:
        path = Path(target)
        path = path if path.is_absolute() else store.root / path
        try:
            rel = str(path.resolve().relative_to(store.root))
        except ValueError:
            continue
        ranked = _match_target(firing, store.root, rel, new_content, overlap)
        census[rel] = census_of(ranked)
        distinct.update(_dedup_key(m) for m in ranked)
        lists.append(_select_top(ranked, top_k))
    return merge_best_matches(lists, top_k), census, len(distinct)


def rank_and_census_for_targets(store: ScarStore,
                                targets: list[tuple[Path | str, str]],
                                top_k: int = DEFAULT_TOP_K,
                                firing: list | None = None,
                                overlap: bool = False,
                                ) -> tuple[list[ScarMatch], dict[str, MatchCensus]]:
    """rank_matches_for_targets plus one census per target, keyed by path
    relative to the store (#286). Taken before the per-target cut and before
    merge_best_matches dedups across files, because the multi-file writers
    log one row per file. A target outside the store gets no entry."""
    matches, census, _distinct = rank_census_and_total_for_targets(
        store, targets, top_k, firing, overlap)
    return matches, census


def rank_matches_for_targets(store: ScarStore,
                             targets: list[tuple[Path | str, str]],
                             top_k: int = DEFAULT_TOP_K,
                             firing: list | None = None,
                             overlap: bool = False) -> list[ScarMatch]:
    """Best matches across path/content pairs with one loaded firing set."""
    return rank_and_census_for_targets(store, targets, top_k, firing,
                                       overlap)[0]


def rank_matches_for_paths(store: ScarStore, paths: list[str], new_content: str,
                           top_k: int = DEFAULT_TOP_K,
                           overlap: bool = False) -> list[ScarMatch]:
    """Best matches across several paths, one store walk, not one per path.
    `overlap` answers a directory query (see `_path_anchor_overlaps`)."""
    return rank_matches_for_targets(
        store, [(path, new_content) for path in paths], top_k, overlap=overlap)


def rank_for_edit(store: ScarStore, target: Path, new_content: str,
                  top_k: int = DEFAULT_TOP_K) -> list[Scar]:
    """Top-k firing scars (active + challenged) relevant to editing `target`."""
    return [m.scar for m in rank_matches_for_edit(store, target, new_content, top_k)]


def _diff_targets(diff_text: str) -> list[tuple[str, str]]:
    """Return (path, added_content) pairs from a unified diff."""
    targets: list[tuple[str, str]] = []
    current: str | None = None
    added: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            if current:
                targets.append((current, "\n".join(added)))
            raw = line[4:].strip()
            current = raw[2:] if raw.startswith("b/") else raw
            if current == "/dev/null":
                current = None
            added = []
        elif current and line.startswith("+") and not line.startswith("+++ "):
            added.append(line[1:])
    if current:
        targets.append((current, "\n".join(added)))
    return targets


def rank_matches_for_diff(store: ScarStore, diff_text: str,
                          top_k: int = DEFAULT_TOP_K) -> list[ScarMatch]:
    """Top-k firing scar matches across a unified diff (one store walk)."""
    return rank_matches_for_targets(store, _diff_targets(diff_text), top_k)


def rank_diff_with_total(store: ScarStore, diff_text: str,
                         top_k: int = DEFAULT_TOP_K) -> tuple[list[ScarMatch], int]:
    """rank_matches_for_diff plus the distinct pre-cut total (#321)."""
    matches, _census, distinct = rank_census_and_total_for_targets(
        store, _diff_targets(diff_text), top_k)
    return matches, distinct


@dataclass(frozen=True)
class Violation:
    scar: Scar
    source: Path      # scar file relative to root
    path: str         # edited file that tripped it
    excerpt: str      # line containing the first match (trimmed ~120 chars)
    evidence: dict


def _violation_details(pattern: str, text: str) -> tuple[str, dict] | None:
    """Display excerpt and evidence from the same first match in capped text.

    Invalid regex returns None, matching _pattern_anchor_matches.
    """
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None
    capped = text[:MAX_ANCHOR_SCAN]
    m = rx.search(capped)
    if m is None:
        return None
    return summarize_match(m)


def classify_origin(pattern: str, written: str, prior: str | None) -> str:
    """Compare distinct full matches in the two bounded samples (#561).

    A rule can match case-insensitively, but the text it matched is exact.
    Repeating an old match is still inherited. Only the label leaves here.
    """
    if prior is None:
        return "unknown"
    rx = _compile_anchor(pattern)
    if rx is None:
        return "unknown"

    def digest(hit: re.Match[str]) -> bytes:
        return hashlib.sha256(hit.group().encode("utf-8", errors="surrogatepass")).digest()

    missing = {digest(hit) for hit in rx.finditer(written[:MAX_ANCHOR_SCAN])}
    if not missing:
        return "unknown"  # callers only ask about rules that matched
    for hit in rx.finditer(prior[:MAX_ANCHOR_SCAN]):
        missing.discard(digest(hit))
        if not missing:
            return "inherited"
    return "introduced"


def _violation_lines(pattern: str, text: str) -> list[tuple[int, str]]:
    """Every (1-based line number, trimmed line) where `pattern` matches.
    Each line is reported once however many times it matches. Invalid regex ->
    [] (lint's job; mirrors _violation_details).

    Scans the WHOLE text, unlike _violation_details: the 64 KiB bound belongs to
    the edit hot path, and the sweep reads files offline that are already capped
    at MAX_CONTENT_BYTES (same reasoning as _pattern_anchor_live). The ReDoS
    defense stays lint._is_redos_prone() at the gate (landmine #11)."""
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return []
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    line_no, pos = 1, 0  # line_no is the line that holds offset `pos`
    for m in rx.finditer(text):
        line_no += text.count("\n", pos, m.start())
        pos = m.start()
        if line_no in seen:
            continue
        seen.add(line_no)
        line_start = text.rfind("\n", 0, pos) + 1
        line_end = text.find("\n", pos)
        if line_end == -1:
            line_end = len(text)
        out.append((line_no, text[line_start:line_end][:120]))
    return out


def _armed_candidates(firing: list, root: Path, rel_path: str):
    """(scar, rel_source) for every firing scar that COULD produce a violation
    on rel_path: armed with a violation regex, not the scar's own file, and
    anchored here.

    Shared by the matcher, origin classification and the verdict-expectation
    check (#277). Kept shared on purpose: if the matcher and expectation ever
    disagreed, the tool would either expect a verdict for a scar the matcher
    never evaluates (an expectation that can never resolve) or evaluate one it
    never expected (a violation with no matching expectation).
    """
    for source, scar in firing:
        if not scar.violation:
            continue
        rel_source = source.relative_to(root)
        # A scar's own body quotes the forbidden construct by design, never
        # count edits to the scar file itself as a violation (#148). Exclusion
        # is per-file only: .scars/-anchored violations (e.g. scar #5) must
        # still fire on OTHER scar files.
        if str(rel_source) == rel_path:
            continue
        # Candidacy: path-proximity anchors only (empty content -> content
        # anchors can never contribute, mirroring the injection anchor gate).
        strength, _ = _anchor_signal(scar, rel_path, "", root)
        if strength <= 0:
            continue
        yield scar, rel_source


# Every installed editing tool declares what can be known before the write.
# A missing or malformed payload never implies an empty prior.
ORIGIN_SOURCE = {
    "Edit": "old_string", "MultiEdit": "old_string", "Write": "disk",
    "apply_patch": "disk", "NotebookEdit": "unknown", "pre_write_code": "unknown",
}


def violation_origins(firing: list, root: Path, rel_path: str, written: str,
                      prior_source: Path | str | None, ids: set[int]) -> dict[str, str]:
    """Origins for armed scars selected on this target, including those
    withheld by a study. A Path requests
    a lazy disk read. A string is supplied prior text, including a known
    empty string for a new file. None means the host cannot tell us."""
    if not ids:
        return {}
    # Even checking eligibility can read source for a symbol anchor.
    selected = [(path, scar) for path, scar in firing
                if scar.id in ids and scar.violation
                and _violation_details(scar.violation, written) is not None]
    rules: dict[str, str | None] = {}
    for scar, _ in _armed_candidates(selected, root, rel_path):
        # Two promoted files can share an id. A log key cannot distinguish
        # them, so leave this verdict unjoined instead of picking a winner.
        key = str(scar.id)
        rules[key] = scar.violation if key not in rules else None
    origins = {}
    for key, pattern in rules.items():
        if pattern is None:
            continue
        if isinstance(prior_source, Path):
            prior_source = _read_source(str(prior_source), before_edit=True)
        origins[key] = classify_origin(pattern, written, prior_source)
    return origins


def _violations_for_target(firing: list, root: Path, rel_path: str,
                           new_content: str) -> list["Violation"]:
    out: list[Violation] = []
    for scar, rel_source in _armed_candidates(firing, root, rel_path):
        details = _violation_details(scar.violation, new_content)
        if details is None:
            continue
        excerpt, evidence = details
        out.append(Violation(scar=scar, source=rel_source,
                             path=rel_path, excerpt=excerpt, evidence=evidence))
    return out


def armed_scar_ids(store: ScarStore, rel_path: str) -> list[int]:
    """Ids of the scars a posttool verdict is owed for on this path (#277).

    Non-empty means a violation was POSSIBLE here, so silence from posttool is
    an unresolved verdict rather than a clean result. Empty means a violation
    was impossible, and nothing is owed.
    """
    return [s.id for s, _ in _armed_candidates(store.firing(), store.root, rel_path)
            if s.id is not None]


def armed_scar_ids_for_targets(
        store: ScarStore,
        targets: list[tuple[Path | str, str]]) -> dict[str, list[int]]:
    """`armed_scar_ids` across path/content pairs with one store walk, keyed by
    the same rel path `find_violations_for_targets` puts on a Violation (#293).

    A host that edits several files per tool call owes a verdict per PATH, not
    per call: one merged answer would attribute one file's arming to all of
    them. Paths with nothing armed are still present, holding an empty list,
    so a caller can tell "walked and found none" from "never looked".
    """
    firing = store.firing()
    out: dict[str, list[int]] = {}
    for target, _new_content in targets:
        path = Path(target)
        path = path if path.is_absolute() else store.root / path
        try:
            rel = str(path.resolve().relative_to(store.root))
        except ValueError:
            continue
        out[rel] = [s.id for s, _ in _armed_candidates(firing, store.root, rel)
                    if s.id is not None]
    return out


def find_violations(store: ScarStore, rel_path: str, new_content: str) -> list[Violation]:
    """Firing scars whose `violation` regex matches new_content on an
    already-anchored path, post-edit tripwire, not injection."""
    return _violations_for_target(store.firing(), store.root, rel_path, new_content)


def find_violations_for_targets(store: ScarStore,
                                targets: list[tuple[Path | str, str]]) -> list[Violation]:
    """Violation matches across path/content pairs with one store walk."""
    firing = store.firing()
    out: list[Violation] = []
    for target, new_content in targets:
        path = Path(target)
        path = path if path.is_absolute() else store.root / path
        try:
            rel = str(path.resolve().relative_to(store.root))
        except ValueError:
            continue
        out.extend(_violations_for_target(firing, store.root, rel, new_content))
    return out


def find_violations_for_diff(store: ScarStore, diff_text: str) -> list[Violation]:
    """Same as find_violations, scanning only added lines per diff file."""
    return find_violations_for_targets(store, _diff_targets(diff_text))
