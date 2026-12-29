# Scar: Technical Specification (Draft 0.1)

Status: largely shipped as of v0.9. Most of this spec describes working software
(see the reference implementation in `src/scar/`). Treat this document as a
description of what the tool does, not a concept draft. One scope note:
**§5 confidence** is a static, human-authored ranking weight; the decay,
uphold, and `scar confirm` dynamics once sketched here were cut (issue #95)
and deferred until scar volume and confirmation data can calibrate a decay
policy without inventing unvalidated constants.

## 1. The scar file

Scars live in `.scars/` at the repo root, one file per scar:

```
.scars/
├── 0001-redis-sessions.deadend.md
├── 0002-vendor-retry-window.fence.md
├── 0003-csv-column-order.landmine.md
└── archive/
    └── 0000-old-resolved-scar.deadend.md
```

Naming: `{seq}-{slug}.{type}.md`. Sequence gives stable short IDs (`scar challenge 1`); slug gives humans a clue; type is in the name so `rg --files` alone tells you the shape of a repo's pain.

### Format

YAML frontmatter + Markdown body. Chosen over pure YAML/JSON because the body is prose for humans *and* injectable context for agents: it must read well.

```markdown
---
id: 1
type: deadend            # deadend | fence | landmine
title: Redis for session storage
severity: high           # low | medium | high | critical
confidence: 0.9          # 0..1, static human-authored ranking weight
created: 2024-03-12
authors: [mara@example.com, "claude-code"]
anchors:
  - path: services/auth/sessions.py
  - symbol: SessionStore        # language-aware symbol anchor
  - pattern: "redis|aioredis"   # approach anchor: fires on matching *new* code anywhere
evidence:
  - pr: 1482
  - incident: INC-2024-0231
  - commit: a3f9c21
expires:
  condition: "sessions become re-derivable from auth tokens"
  review_after: 2027-03-12      # forces a freshness check even without the condition
status: active           # candidate | active | challenged | archived | orphaned | amendment (candidates/ only)
---

We ran Redis-backed sessions for 6 weeks in 2024-Q1. Under memory pressure
Redis evicted live sessions, logging users out mid-checkout (INC-2024-0231,
~$40k attributed loss). Root cause: sessions are not re-derivable, so eviction
is data loss, not cache miss.

Do not reintroduce Redis (or any evicting store) for sessions unless sessions
become stateless/re-derivable. Postgres-backed sessions are intentional.
```

An `id` identifies one scar. `scar lint` reports an id carried by more than one numbered scar file as an error on each of them (two branches that each promote a candidate both take the next number), naming the other files and the next free id. It does not renumber: firing-log rows and evidence notes already reference the number, so which scar keeps it is a human call. Candidates are not checked: promotion assigns their id, and they never fire.

An **amendment** is a file in `candidates/` with `status: amendment` that carries two extra keys, written first in the frontmatter. The status is the one thing that makes a file an amendment: a file is one if and only if its status is `amendment`, whatever keys it holds.

```yaml
amends: 7                 # id of the active or challenged scar to change
amends_base: u...         # fingerprint of that scar's amendable fields when the draft was made (10.17)
```

`amends` is required on an amendment: missing, or a value that is empty, zero, negative, not an integer or quoted (`amends: "3"`), is a lint error and `scar promote` refuses the file. `amends` is a positive integer on one line, unquoted. The same keys on a `status: candidate` file are a lint error that names `status: amendment`, and promote refuses it, so a file is never promoted as a new scar because a key was misread. An archived amendment keeps its keys as history. The key written more than once is the same: which line counts is a guess, so none does, and lint reports that `amends` is written more than once. `amends_base` is `u` followed by 46 characters of unpadded base64url, and without `amends` it is an error. An amendment never carries `id`, an act, a receipt or a `note:` evidence entry of its own: promotion ignores the first three and refuses the last. Active scars never carry either key, so their bytes are unchanged. See 5.1 for what promotion does with them.

Every field except the body is written on one line. The writer refuses a value that holds `\n` or `\r` (`title`, `authors`, an anchor, an evidence entry, `status`, and the rest) with an error that names the field, rather than escape it: a line break in a bare value would start a new key on the next read. An archived amendment whose `amends` could not be read keeps the raw text it was read with, so archiving does not turn an unreadable key into a missing one.

### Reading the frontmatter

A key the file does not contain is an absent key: the field takes its default. A key that is in the file but has no readable value is **present but unreadable**, and the reader never turns that into a default or into another line. The two are different facts, and only the first may be defaulted.

A value is unreadable when it is:

- empty (`title:` with nothing after the colon);
- quoted-empty (`""` or `''`), as a scalar or as a list item, and a quoted blank `promotion_act:` or `promotion_receipt:`;
- comment-only (`key: # note`), the YAML reading, for a scalar field that strips an inline note, and a deeper line below it does not rescue it: a comment is no value, so which line holds the value is a guess (`title`, `pattern`, `command`, `violation`, `revives_if` and `condition` keep a value that starts with `#` as data, as they always did);
- only blanks once unquoted (`title: " "`), for every field the writer writes bare; the fields it writes quoted (`pattern`, `command`, `violation`, `revives_if`, `condition`) keep a blank regex or phrase, which reads back as written;
- a malformed number: `id`, `review_after_firings` (a non-negative integer) or `confidence` (a float) that does not parse;
- an empty column-0 `promotion_act:` or `promotion_receipt:`. These two are the text of its own line, nothing else: only spaces and tabs are trimmed around it, a no-break space or form feed stays part of the value, and a deeper line below is not a continuation (the key is empty);
- a list item with nothing after its key (`- path:`, `- pattern:`, `- symbol:`, `- command:`, `- note:`, `- commit:`, `- pr:`, `- issue:`, `- incident:`, `- url:`). The item is dropped, valid siblings stay readable, and the list is named unreadable.

**List items and `#`.** A list item or evidence value that starts with `#` is data, as it always was: `- issue: #42`, `- pr: #12` and `- note: #42 was the cause` keep their `#`, and a `#` after whitespace later in the value still starts an unquoted note.

**A lone CR.** A scar file is read with its line ends translated, so a lone carriage return ends a line like `\n` does. `severity:<CR>high` is therefore an empty `severity:` followed by a line of its own, and is reported and held back like the same text with `\n`; it is not read as the value `high`.

**Empty `authors:`.** `authors:` with nothing after it (as the last line, or followed only by blank lines) is a key with no readable value, reported like every other one; a rewrite refuses it rather than drop the provenance it stood for. `authors: []` is an empty list and stays valid.

**Continuation.** A value may sit on the line after its key only when that line is indented deeper than the key (a list item is measured at its dash, tabs count as 8 columns), and only the first continuation line is the value. A next line at the same or a lower indent is its own key, never the value of the empty one above it. Blank lines between key and value are skipped, as before. A list dash on its own line, with its list key on a deeper line below (`-` then `    path: src/a.py`), is one entry, the same as `- path: src/a.py`.

**Two readings.** Three shapes mean two things at once, and the reader takes neither: it records the fields they could feed as unreadable (so they fail closed, as above) instead of picking one. A dash alone on its line followed by a list key that is not deeper (`-` then `  path: src/a.py` at the dash's column or lower): the key is the entry's, as the old reader took it, or a sibling of the list; the list is unreadable. A dash alone followed by a deeper scalar key (`-` then `    status: archived`): the key is the entry's by YAML, and the old reader also read it as the scalar; the scalar and the anchors or evidence block around the dash are unreadable, never a default and never a firing change. A `- key:` item with nothing after it whose next deeper line is another item (`- path:` then `    - path: b.py`): the list is unreadable. A dash alone before anything else is an empty entry and starts nothing.

**What an unreadable field does.** Every field has one entry in `READ_RULES` (`model.py`) that says whether it blocks firing, how the writer treats it and what lint says. `scar lint` reports each unreadable field as one error, and suppresses the derived message for it (no "invalid status ''" beside "status is present but empty").

Firing fails closed on the fields a person vouched for. A scar with an unreadable `id`, `type`, `title`, `severity`, `promoted_from`, any anchor list (`path`, `pattern`, `symbol`, `command`) or `status` does not fire, whatever its status says, and is listed as broken wherever broken scars are listed (`scar status`, `scar lint`, the session warning, `scar_query`). An unreadable `confidence` holds the 0.5 rank fallback and every other field is only an error: the scar still fires. One function decides firing for every surface (`Scar.fires`, the status policy plus this rule). The one exception is the amend eligibility check, which asks the status policy alone: a challenged scar can be amended, and `scar amend` refuses a target with an unreadable field before it writes anything, naming each one.

**The writer is the boundary.** `to_text` and signing refuse a scar that has an unreadable field, or no `type`, `title`, `severity` or `status`, with an error that names each field and ends "Nothing was written". So `challenge`, `archive`, `reactivate`, `promote`, an amendment merge and signing exit 1 with no traceback and no change to the file (an empty `status:` is named as an unreadable `status`, not as a lifecycle transition), `orphan --fix-renames` and `reanchor --apply` report the refusal per scar and continue, and no unreadable value is ever written back as a default, dropped, or signed. The one exception is `amends`, which an archived amendment carries back as the raw text it was read with (#528). Duplicate scalar keys are unchanged: the first one counts.

**The writer is the exact inverse of the reader.** One rule covers every single-line field: `to_text` writes a value bare only when that bare text reads back as the same value, and it asks the reader itself rather than keeping a list of characters. A value that does not is written in one pair of double quotes when that reads back as the same value, and refused when no spelling does. A value that starts with `#`, has an outer space, carries a trailing `  # note`, or is wrapped in quotes of its own is therefore written quoted, so a rewrite never changes what a field says (`promoted_by: '#sec-team'` survives `scar challenge`). A `promoted_by_source` with no `promoted_by` is written as it was read. Evidence is held as the value, with its quote pair removed, and the stamped notes commands append are built on the value, so an entry whose value is wrapped in quotes of its own (`note: '"a" and "b"'`) is written like any other field and reads back as itself. A property test pins `parse(to_text(s)) == s` over the whole parity corpus and a seeded fuzz of values.

### Type semantics

- **`deadend`**: protects against *re-attempting an approach*. Primary anchor is often a `pattern` (the approach reappearing anywhere), not a location.
- **`fence`**: protects *existing code from being changed*. Primary anchors are path + symbol + fingerprint of the protected region.
- **`landmine`**: encodes *non-obvious coupling*: anchors on the trigger site, body names the blast radius (as prose and, ideally, a second `- path:` anchor on the coupled site).

## 2. Anchoring model

The hard technical problem. Line numbers are dead on arrival; file paths die on renames; the system must degrade loudly, never silently.

Four anchor classes, used in combination:

1. **Path anchors**: file or directory prefixes. A directory with a trailing slash or a file path both work; wildcards are not expanded. Cheap, survive content change, die on rename (mitigated by git rename tracking during re-anchor).
2. **Symbol anchors**: function/class/method names resolved via tree-sitter. Survive moves within and across files in the same repo. Primary anchor class for fences.
   For orphan detection (#337) a symbol anchor is live while its definition resolves: `path::name` in that file, a bare name in any tracked file the `[symbols]` extra can parse. Without the extra it cannot be checked, so it holds the scar alive the way a command anchor does, and `scar lint` prints one `symbols-unchecked` hint per run. A gate must not read that as live (#492). Each gate refuses on its own predicate, owned by `orphan.py`: `--fail-orphans` exits 1 when a firing scar's orphan verdict rests on symbol anchors that could not be checked (every command, path and pattern anchor is dead or absent, so only the symbols could keep it alive); `--fail-partial-rot` exits 1 when a scar has a symbol anchor that could not be checked beside another anchor that could be live, a live command, path or pattern anchor or a second symbol anchor (partial rot is undecidable); one scar can be undecided for both gates. A live non-symbol anchor settles the orphan verdict, so a scar with a live path anchor never makes `--fail-orphans` refuse. `--allow-unchecked-symbols` releases both, counting the symbol anchors as live. On the human channel the reason is a stderr line naming the scars (a scar without an id by its file) and the fix (install `scar-cli[symbols]`, or pass the flag). Plain `scar lint` keeps the hint and exit 0. A symbol anchor that resolves nowhere is also reported as partial rot (#343) when another anchor of the same scar is still live, and `scar lint --json` lists it in `partial_rot[].dead_symbol_anchors`.
3. **Pattern anchors**: regex/AST patterns over *new* code (diff-scoped, not whole-repo). The only anchor class that can catch a dead end being re-attempted in a brand-new file. Powers `deadend` enforcement.
4. **Command anchors** (#175): regexes over a *shell command about to execute* (`PreToolUse:Bash` and `scar inject --command`). The only anchor class with a firing surface for run-a-command mistakes: knowledge like "bare `uv sync` strips extras" has no edit to anchor to. Never matched against paths or content (structurally immune to self-match/partial-rot) and exempt from content liveness; `review_after` is the freshness mechanism.

Plus a **content fingerprint** (normalized-token hash of the protected region) used not for matching but for *drift detection*: fingerprint drift is an advisory warning surfaced by `scar orphan` and `scar lint`. The `orphaned` transition itself is driven by the location anchors (a scar orphans when all of its path/pattern/symbol anchors go dead) and surfaces in `scar status` and CI as "this knowledge has come loose: re-anchor or archive." Orphaned ≠ deleted, ever.

## 3. CLI surface (v0)

```
scar init                 # create .scars/ with a seeded example candidate; installs nothing (hooks are explicit: scar hook install)
scar check <path|diff>    # scars relevant to a path or staged diff; --exit-code fails on any firing scar or violation, --fail-violations (with --diff) only on a tripped violation pattern
scar sweep                # run every armed violation over the whole tree; read-only, exit 0 unless --exit-code
scar why <path>           # human-readable history of pain for a file/dir
scar challenge <id>       # open a challenge: contest staleness with evidence
scar reactivate <id>      # return a challenged or orphaned scar to active (refused while every anchor is dead)
scar harvest              # mine git history, emit candidate scars to .scars/candidates/
scar amend <id>           # scaffold an amendment (status: amendment) for an active or challenged scar into .scars/candidates/ (writes nothing else)
scar promote <candidate>  # candidate -> active; an amendment (status: amendment) changes its target in place and is removed, after a y/N (--yes to skip the question)
scar status               # active/orphaned/challenged/expiring counts; repo health
scar inject --path <p>    # machine mode: top-k scars for one edit as hook JSON
scar inject --diff <d>    # machine mode: top-k scars for a unified diff as hook JSON
scar brief --compact      # paste-ready scar block for sub-agent launch prompts
scar mcp                  # stdio MCP server for MCP-capable agents
scar agent config <name>  # print setup snippets for supported agent runtimes
```

An interactive `scar add` authoring command was specced but intentionally never
built: copying `.scars/template.md` into `candidates/` plus `scar promote`
covers authoring without a bespoke command. Shipped
extras not shown above: `lint`, `orphan`, `hook`, `skill`.

When the reader of stdout leaves early (`scar stats --all-repos | head -1`),
any command ends quietly with exit status 141 (128 + SIGPIPE), never 0 and
never the 1 that means findings. A command that was still working may have
stopped part-way, so 141 does not say what it wrote. A broken pipe from
anything other than stdout is still reported as an error.

## 4. Agent integration

### 4.1 Claude Code hook (reference implementation)

`PreToolUse` on `Edit|Write|MultiEdit|NotebookEdit`:

1. Resolve target path(s) from tool input.
2. `scar inject --path <target> --top-k 3` → ranked scars (severity × confidence × anchor match strength).
3. Emit as `additionalContext`. Advisory: never blocks the tool call.

Also `PostToolUse`/stop-hook prompt: *"You appear to have abandoned approach X after error Y. Author a `deadend` candidate?"* This is the auto-authorship loop.

### 4.2 MCP server

`scar mcp` exposes: `scar_query(paths|content|diff)` (each match also carries `amends` and `amends_base`: `amends` is `null` and `amends_base` is `""` on active scars), `scar_why(path)` (its records also carry `amends` and `amends_base`: `amends` is `null` and `amends_base` is `""` on active scars), `scar_draft(type, title, body, anchors, evidence)` (writes to `candidates/`, never directly to active; it refuses an `amends` argument, because amendments are drafted with `scar amend <id>`, which carries the anchors the tool would drop). Intended for any MCP-capable agent (Codex, Cursor, Windsurf, opencode, custom). Stdio transport is newline-delimited JSON per the MCP spec ([#162](https://github.com/Daily-Nerd/Scar/issues/162), fixed).

### 4.3 Ranking and the fatigue budget

Hard rule: **max 3 scars injected per edit, max ~120 words each.** A scar system that warns constantly is a scar system that gets uninstalled. Ranking: `severity_weight × confidence × anchor_specificity`, sorted descending (`confidence` is the static authored weight, see §5). Everything else is reachable via `scar why` but not pushed. The cut is never silent (#321): when more scars matched than the cap allows, the injection header reads `3 of 5 matched shown` (the count is distinct scars, taken before the cut). With no census the header makes no claim about a total, and when nothing was cut it is unchanged.

## 5. Lifecycle

```
candidate ──promote──▶ active ──challenge──▶ challenged
                        ▲  │                     │
                        │  └──orphan --apply──▶ orphaned   (every anchor dead)
                        │                        │
                        └──────reactivate────────┘   (from challenged or orphaned)

any status but archived ──archive──▶ archived   (terminal)
```

| From | To | Command |
|---|---|---|
| candidate | active | `scar promote` |
| active, orphaned | challenged | `scar challenge` |
| active, challenged | orphaned | `scar orphan --apply` (every anchor dead) |
| challenged, orphaned | active | `scar reactivate` (an orphaned scar needs a live anchor) |
| candidate, amendment, active, challenged, orphaned | archived | `scar archive` |

An `amendment` is a file's status, not a scar's: promote consumes it (the file is removed, the target's content is rewritten and the target keeps its own status), so there is no move from `amendment` to `active`. It can only be archived, in place, with its history kept (5.1).

Each move writes a dated evidence note that names who made it (see
"Who did it" below). `archived` is terminal. The legal
moves, and for each status whether it fires, can be signed and has its act
judged by lint, are one table (`LIFECYCLE` in `model.py`, read through the
store). `reanchor --apply` rewrites anchors and never changes a status.

**Who did it.** Every write that changes a scar's status or record (`challenge`,
`reactivate`, `archive`, `orphan --apply`, `orphan --fix-renames`,
`reanchor --apply`) ends the evidence note it appends with an actor stamp:

```
note: challenged 2026-12-01: vendor fixed it (by Ana, explicit)
note: reanchored 2026-12-01: path a -> b (tier: high) (by Ana, explicit)
```

The stamp is `(by <name>, <source>)`, last in the note's value. A quote after it
is part of the value, never a stamp's closing quote. The name is resolved the way `scar promote` resolves
`promoted_by`: `--reviewer` if given (source `explicit`), else `git config
user.name` (source `git-config-interactive` when stdin is a terminal,
`git-config` otherwise, the same two values as `promoted_by_source`). With
neither, the note says `(by unknown, unresolved)`. One helper decides this for
promote and for every note. The store's write gate refuses a status or record
change whose added notes carry no stamp (`UnrecordedRewrite`), so a new command
cannot skip it. Notes written before this existed have no stamp and still parse
and lint clean.

This is a record, not a check. What is enforced is narrow: a signed scar needs a
presence touch to be rewritten. Everything else records the actor and is
advisory; nothing verifies that the name is a person, and CI is kept away from
these commands by not passing them, not by a gate.

- Confidence is a static, human-authored ranking weight (0..1); the tool does not currently mutate it. Dynamic confidence (decay toward a floor without confirmations, an uphold bump on a survived challenge, and an explicit `scar confirm <id>`) is deferred until scar volume and confirmation data can calibrate a decay policy without unvalidated constants (issue #95).
- `review_after` forces periodic human contact with old scars; CI can warn on overdue reviews.
- `review_after_firings` is the count-based sibling of `review_after`: once a scar has fired N times *since the last commit that touched its file*, `scar status` and `scar lint` escalate it from an ambient warning to an explicit review flag. Revising the scar re-affirms it and restarts the count; archiving it silences the flag because archived scars do not fire. Absent ⇒ per-type default (`landmine` 10, `fence` 15, `deadend` disabled); `0` ⇒ never escalate. Advisory by default: `scar lint --fail-firing-review` opts into a non-zero exit. Escalation reports only; it never archives or challenges a scar (ADR-4: escalation reports, it does not move a scar's status).
- Partial rot (a dead anchor on a scar whose other anchors still live) is advisory by default. `scar lint --fail-partial-rot` opts into a non-zero exit when any is found, and the GitHub Action exposes it as the `fail-partial-rot` input (default `false`). It is independent of `--fail-orphans`: neither implies the other. Partial rot is computed from git, so when git is unavailable the list is empty and the gate passes, matching `--fail-orphans` (#91).
- When the reset point cannot be determined (untracked scar file, or no git history), the count reported is a **lifetime** count and says so. A since-revision count and a lifetime count are different quantities and must never share one label.
- Archive keeps everything: Scar's own history is negative knowledge.

### 5.1 Amending an active scar

Changing what an active scar says is not a transition of that scar: its status, id, file name and history stay. The change goes through an amendment file (`status: amendment`), so the human gate of `promote` still applies.

1. `scar amend 7` writes `.scars/candidates/amend-7-<slug>.md` with `status: amendment`: the scar's amendable fields, `amends: 7` and `amends_base` (10.17), a placeholder in `authors` that lint rejects until it is replaced, and nothing else. It refuses a missing, candidate, orphaned or archived target, a second pending amendment for the same id, and, under an org, a challenged target. An archived amendment candidate stays in `candidates/` as history, so a new draft takes the next free name (`amend-7-<slug>-2.md`).
2. The author edits the candidate. `scar lint` judges it (missing target, status, type change, a `note:` entry, a base that no longer matches, nothing changed).
3. `scar promote amend-7-<slug>.md` prints the diff of the target's own bytes against the bytes that will be written (so a key, comment or line the rewrite drops or moves shows), then asks `y/N`. Every target is read again after the last answer and before the first write; one that changed writes nothing. `--yes` skips the question and still prints the diff. Without a terminal and without `--yes` it refuses. New scars in the same batch never ask. A "no" stops the batch before any write.

The classification is one list of fields in `record.py`. **Amendable** (taken from the candidate): `title`, `severity`, `confidence`, the four anchor lists, `expires_condition`, `review_after`, `review_after_firings`, `violation`, `revives_if`, `body`. **Preserved** (kept from the target): `id`, `type`, `status`, `created`, `authors`, `promoted_by`, `promoted_by_source`, `promotion_act`, `promotion_receipt`, `promoted_from`, and `evidence`, to which the non-note entries of the candidate that the target does not already hold are appended. Everything a candidate says in a preserved field is ignored, never merged. `type` must be equal, since it is part of the file name.

One dated note is appended in the same write, stamped with the actor like every other note: `amended <date>: from candidates/<name>, drafted by <authors> (by <name>, <source>)`. The write goes through the gate of 10.8. Under an org the target must be active, the act is renewed in the same write after one touch, and a cancelled touch writes nothing (10.12). A challenged target is amended only when no org is configured; lint, `scar amend`, the review queue and `scar promote` read the same verdict, org included. Only an active or challenged scar can be amended; an orphaned one is reactivated or reanchored first.

An amendment is consumed by promote or retired by `scar archive`; it never becomes an active scar. `archived` stays terminal.

Version skew: a CLI older than the release that added amendments knows only `status: candidate` as promotable, so it refuses an amendment file (`status is amendment, only candidate can be promoted`) and its `scar lint` reports `invalid status 'amendment'`. Nothing is promoted and no duplicate scar is written. Update that CLI to use amendments; pinning `scar-version` in `scar.yml` only governs CI, not a local promote, which is why the status carries the control.

## 6. Harvest heuristics (v0)

| Signal | Candidate type |
|---|---|
| `revert` commits / `git revert` parents | deadend |
| Dependency added then removed within N months (lockfile diff walk) | deadend |
| Issue reopened ≥2 times | landmine or deadend |
| File with high churn followed by long stability + "fix"-dense messages | fence |
| Comment archaeology: `DO NOT`, `HACK`, `don't remove`, `load-bearing` | fence |

All harvest output is `candidates/`, never active. Precision over recall: a harvest that produces 50 junk candidates kills trust on day one.

**Ranking is calibrated for code-heavy repos (out-of-regime on GitOps).** The signal type-prior (`revert > deleted > flapping > comment`) assumes reverts and component removals mark genuine deadends. That holds on application/library repos, where a revert is a real retreat and a deletion is a real retirement. It **inverts** on flap-heavy GitOps/config repos, where reverts and removals are routine deployment churn (an `A → B → A` config flap returns to origin, so it was never load-bearing; an app "death" is often a temporary teardown). Labeled measurement bears this out: positive lift across `precision@{5,10,20,30}` on a code-heavy repo, negative lift through `precision@20` on a GitOps repo. Treat harvest *ranking* on GitOps repos as unreliable, candidates are still surfaced, but the order carries little signal. A single prior cannot fit both regimes; repo-class-aware scoring is deferred until enough labeled repos exist per class to tune it without overfitting.

## 7. Non-goals (v0)

- No hosted service, no accounts, no telemetry. A file format and a binary.
- No blocking enforcement by default (CI may opt in to `--strict` for `critical` scars).
- No cross-repo graph (that's the eventual paid layer, and it's premature).
- No attempt to auto-detect fences from code alone: humans and agents author; harvest only *proposes*.

## 8. Open questions

1. Anchor resolution quality across languages: tree-sitter coverage is good, but symbol semantics differ; how bad is the long tail?
2. **RESOLVED.** Pattern anchors ship as regex, diff-scoped (tested against edited paths and *new* content). AST patterns are deferred; regex-first was accepted and the false-positive rate is managed by the ReDoS/lint gate.
3. **RESOLVED.** Monorepos use a single root `.scars/` with path scoping (nearest-ancestor discovery), not `.scars/` per package.
4. **RESOLVED.** No pre-ranked binary index is needed: a live stdlib parse of `.scars/` ranks under the hook latency budget. Revisit only if a repo's scar count ever pushes past it.
5. **OPEN** (tracked). Authorship trust: agent-authored scars marked `authors: ["claude-code"]`. Should they start at a lower *static* confidence than human-authored ones? This no longer depends on the (now-cut) §5 dynamics; it could ship as a simple authored-default policy. Deferred with the rest of confidence tuning (issue #95).

## 9. Machine-readable output contract

Eleven subcommands accept `--json`: `lint`, `status`, `check`, `sweep`, `why`,
`stats`, `gc`, `orphan`, `reanchor`, `draft-check`, `resign`. Two more are machine-mode by
design: `scar inject` (hook JSON or silence) and `scar brief --compact`.

Everything in this section is a **promise to external consumers**. It exists
because a caller that parses this output (an agent runtime, another tool, a
sibling project probing `scar` as an optional external binary) needs to know
what it may rely on and what may move under it.

### 9.1 Compatibility policy

- **Guaranteed keys** (§9.3) are present on every successful `--json` run of
  that subcommand, with the stated type. Removing one, renaming one, or
  changing its type is a **breaking change**.
- **One exception to "every run".** `draft-check` can end without analyzing
  anything; its **skip object** then carries `triggered` and `reason` only (see
  the `draft-check` paragraph under §9.3). A consumer reads `reason` first.
- **New keys may appear in any release.** Consumers MUST ignore unknown keys.
  Adding a key is *not* breaking, so do not assert on an exact key set.
- **List order is not guaranteed** unless stated. `stats.per_scar` is the one
  exception: it is sorted by descending `count`, then ascending `id`.
- **`--json` implies machine mode.** It is never Rich-rendered and never
  TTY-gated. Human-facing stdout is a separate, unpromised surface: parsing
  it is unsupported and it *will* change.
- **Unsupported surfaces.** The `.scars/*.md` files, the raw
  `firing-log.jsonl`, `candidate-activity.jsonl`, `near-miss.jsonl`, and the marker files under machine
  state are internal.
  They have changed shape and will again. Consume the CLI, not the store.
- **Where machine state lives.** Scar's code, `scar agent doctor` and these docs
  name it `~/.scar/state/`, or the folder named by `SCAR_STATE_DIR`, which wins
  and makes no filesystem call. When `~/.claude` exists,
  `~/.scar/state` is a symlink to `~/.claude/scar-state`, where the bytes still
  live, so an older Scar and a newer one write the same files. The bytes move
  once, in a later release that drops support for older CLIs. When
  ~/.claude does not exist, `~/.scar/state` is a real folder Scar made and
  marked, and nothing under `~/.claude` is ever created. When the link cannot be made (`~/.scar` is a
  file or unwritable, symlinks are unsupported, `~/.scar/state` already exists
  as a real folder, or it is a link pointing somewhere else) Scar writes to
  `~/.claude/scar-state` directly when `~/.claude` exists, never through a
  foreign link, and moves and deletes nothing. When `~/.claude` does not exist
  Scar writes no state at all and never creates `~/.claude`: hooks stay silent,
  and a non-hook command repeats the notice every time. Either way
  `scar agent doctor` says why, and a non-hook command says it on stderr. An empty
  `SCAR_STATE_DIR` is treated as unset. The path inside `gc --json`
  (`fp_log.path`) follows the link.

### 9.2 `null` means refused, not zero

These `stats` fields are nullable for a reason, and the distinction is
load-bearing:

| Field | `null` when | Why |
|---|---|---|
| `injection_rate` | zero-hit passes are not being logged | Without `SCAR_LOG_ZERO_HITS=1` the log contains only edits that *matched*, so firings/edits is 100% by construction: a flattering number measuring nothing (#217). |
| `retrieval_misses` | `instrument_disconnected` is `true` | Every violation in such a window has no prior firing *by construction*, so the count measures a broken install, not retrieval (#235, #237). |
| `per_scar[].violations` | the entry's `armed_firings` is 0 | No filtered firing of the scar could be judged: none carried a `violation:` tripwire, the rows are too old to say, or the scar was shown only before commands, so nothing could have been observed (#544, #571). |

In each case `null` is a deliberate refusal to report an undefined quantity.
The `--repo` view can refuse a pooled value that one repository alone would
report, and adds a nullable `per_repo[].never_fired` (§9.19).

> A consumer that coerces `null` to `0` publishes a confident false number.
> This is not hypothetical: it is the exact failure that produced a retrieval
> figure this project had to publicly retract. **Propagate the refusal.**

Related: `retrieval_misses` is a **floor, not a rate** even when non-null:
misses on scars carrying no `violation:` pattern are not observable from the
firing log at all. Never present it as a percentage.

`instrument_disconnected: true` reports an *observed impossibility* (violations
recorded with zero edits observed). `false` is not a clean bill of health: an
empty log is silent, not healthy.

### 9.3 Guaranteed keys

Top-level keys, and the keys of each object inside the listed arrays.

| Command | Guaranteed top-level | Array item keys |
|---|---|---|
| `lint` | `files` int, `findings` array, `failed` int, `orphans`, `partial_rot`, `symbol_drift`, `revivals`, `reverse_hints`, `unreachable_evidence` arrays, `symbols_unchecked` array of int, `gates_refused` array (empty unless a requested gate refused, #492), `shallow_clone` bool. `symbols_unchecked_files` array of str names the unchecked scars that have no id. `candidate_activity` array (additive, see "Candidate activity" below) | `findings[]`: `file`, `level`, `message`. `gates_refused[]`: `gate` str (`fail-orphans` or `fail-partial-rot`), `scar_ids` array of int, `files` array of str, `files_without_id` array of str, `reason` str |
| `status` | `scars_dir` str, `active`, `challenged`, `candidates`, `amendments` (additive), `review_due, `orphan_detected`, `orphaned`, `partial_rot`, `broken` arrays, `counts` object | `active[]`: `id`, `type`, `severity`, `title`. `candidates[]` are strings and include the amendments awaiting promote; `amendments[]` names which of them are amendments (`counts.amendments` is its length, additive). `counts`: `active`, `candidates`, `orphan_detected`, `orphaned`, `partial_rot`, `broken`. `candidate_activity` array (additive, see "Candidate activity" below); `counts.candidate_activity_over_threshold` int **or null** (additive) |
| `check` | `paths` array of str, `scars` array | `scars[]`: `id`, `type`, `severity`, `confidence`, `status`, `title`, `body` |
| `sweep` | `files` int (tracked files swept), `skipped` int (tracked files with no readable content: oversized or binary), `scars` int (scars armed on at least one swept file), `hits` array | `hits[]`: `id` int, `type`, `severity`, `title`, `source` (scar file, repo-relative), `path`, `line` int (1-based), `excerpt` |
| `why` | `path` str, `records` array | `records[]`: `id`, `type`, `status`, `title`, `file`, `body` |
| `stats` | `repo` str, `total_firings` int, `per_scar` array, `most_fired` int, `last_fired` str, `never_fired` array of int, `demotions` int, `demotions_path_only` int, `demotions_cooldown` int, `demotions_reason_unknown` int, `census_known` int, `census_unknown` int, `cofires_per_edit` float **or null**, `edits_multi_fire` int, `path_only_ratio` float **or null**, `edits_observed` int, `injection_rate` float **or null**, `retrieval_misses` int **or null**, `instrument_disconnected` bool, `posttool_silent` bool, `last_fired_age_days` int, `armed_firings` int, `armed_unknown` int, `verdicts_expected` int, `verdicts_observed` int, `verdicts_unresolved` int, `verdicts_unplaceable` int, `firings_block_capable` int, `firings_advisory` int, `firings_block_unknown` int, `all_firings_advisory` bool, `firings_context_known` int, `firings_context_unknown` int, `command_firings` int, `firings_kind_unknown` int, `advisories` array, `compliance` object (§9.12). `rollup` object (additive, §9.18), also on each `--all-repos` group and the `--repo` view (whose other keys are in §9.19). `window` object **only when `--since`/`--until` is given** | `per_scar[]`: `id`, `count` int, `command_count` int (additive), `armed_firings` int, `armed_unknown` int, `violations` int **or null**, `violations_unmatched` int, `last_fired` str **or null**, `counted_since` str **or null** (additive). `rollup`: `firings`, `left_out`, `left_out_violations`, `unreadable` ints, `counted_since`, `through` str **or null**. `window`: `since`, `until`, `excluded_undated`. `compliance`: `F`, `V`, `rate`, `violations_unmatched`, `verdicts_expected`, `verdicts_observed`, `verdicts_resolved`, `verdict_completeness`, `top_scar` (`repo`, `id`, `share`, `F`, `V`, `rate`) |
| `gc` | `removed_markers` int, `dropped_firings` int, `dropped_candidate_rows` int (additive), `folded_firings` int, `rollup_unreadable` int, `log_busy` bool (all three additive, §9.18), `dry_run` bool, `candidates` array, `fp_log` object | `candidates[]`: `name`, `age_days`, `amendment` (bool, additive: the file is an amendment). `fp_log`: `present`, `size`, `lines`, `path` (the state-dir log, #341), `legacy` (`null`, or `path` + `lines` of a leftover `.scars/candidates/fp-log.txt`) |
| `orphan` | `orphan_detected`, `partial_rot` arrays (list mode). `--apply`: `orphaned` bool, `scar_id` int, `path` str, `reason` str. `--fix-renames`: `fixed`, `skipped`, `refused` arrays | `--fix-renames` `fixed[]`: `scar_id` int, `renamed` object, `signed` bool. `refused[]`: `scar_id` int, `reason` str, `touch_spent` bool |
| `reanchor` | `proposals`, `pattern_diagnostics` arrays (list mode). `--apply`: `fixed`, `skipped`, `refused` arrays | `--apply` `fixed[]`: `anchor_kind`, `dead_anchor`, `proposed_anchor`, `signed` bool. `refused[]`: `scar_id` int, `reason` str, `touch_spent` bool |
| `resign` | `signed` bool, `id` int. `path` str **only when `signed` is true**; `reason` str and `touch_spent` bool **only when it is false** | none |
| `draft-check` | `triggered` bool **or null**, `revert_language`, `revert_commits`, `reset_hard`, `churn` ints. `message` str **only when `triggered` is true** (and a store exists). `reason` str **only when something stopped the nudge**: `not_git_repo`, `throttled`, `no_store`, `error`. A skip object (nothing analyzed) is `triggered` (`null`) plus `reason` only, with no counts; see the table after §9.3 | n/a |

`lint` also carries an additive `amendments` array, not part of the guaranteed set: one object per amendment (`status: amendment`) that passed its own lint, with `candidate` (repo-relative path), `target_id` (int), `target_file` (str, or `null` when no scar has that id) and `stale` (bool). A verdict error (no such scar, an archived or orphaned target, a changed type, a `note:` entry, a no-op) is a `findings[]` error and fails the run. A stale base is a warning and does not.

`lint --review-queue` marks the target's own row with `amendment pending` (suggested command: `scar promote <candidate file>`) or `amendment stale (scar changed since the draft)` (suggested command: `scar amend <id>` after deleting the candidate). The candidate's file name appears only inside a code span; no title, body or author of the candidate reaches the queue.

`gc` mutates state. A consumer that only wants to observe MUST pass
`--dry-run`; `dry_run` echoes back which mode ran. What it keeps of the rows it
trims is described in §9.18.

Each `stats.per_scar` entry, in the default view, in each `--all-repos`
group and in the `--repo` view, is computed over the filtered records from the same tallies as
`compliance` (§9.12):

- `count`: firings of the scar. A match withheld by a reminder experiment is not one
- `command_count`: the part of `count` shown before a command (`anchor_kind: "command"`), which can never be judged. Unlike the top-level `command_firings`, which counts rows still in the log, it counts scar firings and includes the gc rollup
- `armed_firings`: firings that could be judged and where the scar was in the row's `armed_ids`. They sum to `compliance.F`
- `armed_unknown`: firings that could be judged, on rows that predate `armed_ids` or carry an unreadable one. They sum to `armed_unknown`
- `violations`: violations that count toward `compliance.V`, and they sum to it. **`null` when `armed_firings` is 0, never 0**
- `violations_unmatched`: observed violations of the scar with no earlier armed firing on that target. They sum to `compliance.violations_unmatched`
- `last_fired`: `ts` of the newest filtered firing; `null` when there is none, as for a scar that only has a violation
- `counted_since`: `ts` of the oldest firing or violation counted into the entry, from the log or the gc rollup (§9.18); `null` when none is dated

Armedness comes from each row, never from the scar files of today. A scar
becomes judgeable from the firings recorded after it gains a `violation:`
regex; earlier firings stay as they were.

`violations` became nullable, and stopped including unmatched violations, in
the release that added these keys (#544). That was a breaking change (§9.1).

`stats` also guarantees integer `violation_evidence_summarized` and
`violation_evidence_unknown` keys, including in each `--all-repos` group.
They count individual violations, not rows: a row with two violated scars
contributes two. Summarized means a valid write-time summary exists; unknown
means missing, malformed, or an unsupported summary format. Neither means
adjudicated. See §9.11 for the capture policy and its limits.

`stats.violation_origin.per_scar` reports how many observed violations
matched text already present before the edit. See §9.16 for the four counts
and how to interpret missing history.

`stats.holdout` describes opt-in reminder experiments (§9.17). The default
is `{"active": false, "per_scar": []}`. Each `--all-repos` group has its own
block, as it does for `violation_origin`.

`stats.armed_firings` counts firings on scars that carried a `violation:`
tripwire at the moment they fired; `armed_unknown` counts firings on log rows
written before that was recorded. A scar with no tripwire can never be recorded
as violated, so `armed_firings` is the honest denominator for a compliance
ratio: `total_firings` includes events incapable of failing.

`armed_unknown` is never folded into either side. Armedness is a property of
the past, and today's `.scars/` cannot answer it: a scar armed last week was
not armed last month, so inferring it would rewrite history in the flattering
direction. Consumers must treat it as unplaceable, not as zero.

**Arming dates are not on the row, and will not be.** For every row written
by 0.21.0 or later, `armed_ids` records armedness at the moment of firing,
which is strictly more accurate than gating on an arming date: a scar that was
armed, disarmed and re-armed is placed correctly by `armed_ids` and wrongly by
any single date. A date field would add nothing for those rows. For rows
written before 0.21.0 it would add nothing either, because they are never
backfilled. That makes the gap permanent and bounded: any armed-window number
computed over rows that predate `armed_ids` is correct only if the arming
dates were reconstructed from git history, and it is not reproducible from
the log alone. The procedure is documented beside the one published number
that depends on it (the methodology page), and `armed_unknown` names exactly
the rows it applies to.

**Which firings can be judged** (#571). Tripwires are checked after edits only.
A row with `anchor_kind: "command"` was shown before a command, so nothing could
have been observed: it never counts toward `armed_firings`, `armed_unknown`,
`compliance.F`, `verdicts_expected`, `verdicts_unresolved` or
`verdicts_unplaceable`, whatever its `armed_ids` or `verdict_expected` say. It
still counts in `count`, `total_firings`, `command_firings` and
`command_count`. Its `armed_ids` keeps recording that the scar carried a
tripwire, and new command rows write `verdict_expected: false`. Only the exact
value `"command"` is excluded: a row with a missing or unrecognised
`anchor_kind` is treated as before, because its kind is unknown. A command row
without `armed_ids` is not `armed_unknown` either, since knowing whether the
scar was armed would not make it judgeable.

The rule applies when the log is read, so rows already written are covered.
`F` and the rate can therefore move for a log that holds command firings: `F`
drops by the armed command firings, so a rate with `V` above 0 goes up, and `F`
reaching 0 makes the rate `null`. Verdict figures lose the verdicts that could
never arrive. The reminder experiment counts of §9.17 are not changed by this
rule: they join a violation by session, not by the firing.

**Candidate activity** (additive, not part of the guaranteed set).

`status --json` and `lint --json` carry an additive `candidate_activity` array: one object per pending candidate (status `candidate`; amendments, archived and unreadable files are not listed), zero included. Keys:

- `file`: repo-relative path under `.scars/`, `candidates/<name>.md`.
- `matched`: how many times the shared matcher matched the candidate's CURRENT anchors on this machine. It counts shared-matcher matches on every runtime, the same matcher an active scar gets. It is not a firing count (Windsurf logs only blocks, while a candidate match is recorded whenever it matches). Rows keep their `runtime`, so a per-runtime view can be added later.
- `first_seen`, `last_seen`: timestamps (naive local, like the firing log) or `null` when there is none.
- `earlier_anchor_rows`: rows recorded against earlier anchors. Editing an anchor restarts `matched` at 0 and moves the old rows here.
- `threshold`: `candidate_review_after_matches` (10.6), or `null` when `config.json` cannot be read or the key is invalid.
- `over_threshold`: `threshold > 0 and matched >= threshold`, or `null` when `threshold` is `null` or the entry is not measured.
- `breadth`: `null`, or a list of `{anchor, kind, covered, tracked, share}`. `null` means not measured (a repository with fewer than 20 tracked files, or no git); it is never `[]` for that case. A pattern anchor that may not run (it does not compile, or lint calls it ReDoS-prone) is left out of the list, and the entry's other anchors are still measured.
- `not_measured`: the string `"no_state"`, present only when Scar writes no state on this machine (the `~/.claude` case in 9.1). It means exactly that: Scar cannot record or read matches here. `matched`, `over_threshold`, `first_seen`, `last_seen` and `earlier_anchor_rows` are then `null`, never 0, because a zero would read as a candidate that was measured and stayed quiet. The key is absent when measured, and with a real state folder and no rows `matched` is a true 0 for this machine.

`counts.candidate_activity_over_threshold` counts entries with `over_threshold` true. It is `null`, not 0, when Scar writes no state on this machine.

The counts are local to this machine and are empty in CI and on a fresh checkout: they come from `candidate-activity.jsonl` in the machine state folder, which no checkout carries. They are a floor: older hooks do not write the file and `scar gc` truncates it. The hook only records. It never shows a candidate to an agent, and hook, `inject`, `check` and MCP output are byte-identical with or without pending candidates. The recording runs after the hook has spoken and logged, builds nothing when no candidate matched, and any failure in it (including reading the call's signals) is a `candidate-activity` row in the hook failure log and never changes output or the exit code. One tool call that reaches Scar through two hook channels is counted once, by its `edit_id`; rows without one are never merged.

`lint --review-queue` adds one row per candidate whose `over_threshold` is true, naming the file in a code span with the count, the dates and the broadest anchor share, and suggesting `scar promote` or `scar archive`. No anchor text reaches the queue, and an unmeasured candidate never gets a row. The queue's closing note says candidate match counts come from this machine's log and are empty in CI. `lint` also warns when a pending candidate's anchor covers a large share of tracked files, as it does for active scars, with no change to the exit code.

`scar gc` caps `candidate-activity.jsonl` on its own with `--max-firings`; `dropped_candidate_rows` reports it, and no firing-log line is touched.

### 9.4 Both halves of the pipeline are watched

`instrument_disconnected` reports the **precheck** half dying: violations
recorded with no precheck rows, so no scar could have fired.

`posttool_silent` reports the **posttool** half dying: armed scars fired, and
no posttool verdict was ever recorded. This is the more dangerous direction,
because it produces zero violations against a full firing count, which reads
as perfect compliance. Before it existed the two were byte-identical.

The posttool hook records a verdict on a **clean** edit as well as a violating
one, whenever a violation was possible on that path. That is what makes silence
meaningful: absence of a verdict is `verdicts_unresolved`, never a pass.

Every runtime does this: Claude Code, Codex and Windsurf alike. A host that
recorded only violations would report its own healthy install as a dead hook,
because its precheck rows raise an expectation nothing there ever resolves. A
host that edits several files in one tool call owes one verdict row per path,
not per call.

Both flags are one-directional, exactly like the rest of this section. They can
show an instrument is broken. Neither certifies one healthy: observing a verdict
withdraws the alarm and claims nothing further.

`verdicts_unplaceable` counts armed firings shown before an edit, or of unknown kind, that can be neither resolved nor
called unresolved, because the row predates the mechanism or carries no
`edit_id` to join on. Same rule as `armed_unknown`: never folded into either
side.

Being armed is not the same as being resolvable. `armed_ids` says a verdict was
*owed*; a separate marker on the precheck row says the writer could also
*produce* one. Every row written before the mechanism existed is armed and
permanently unresolvable, so gating on armedness alone would make a working
install report a broken one the moment it upgraded.

> An armed firing with no verdict means **UNKNOWN**. A consumer that reads it
> as compliance republishes the exact failure this section exists to prevent.

### 9.5 Capability travels with the claim

Zero violations on a host that could refuse an edit, and zero violations where
refusing was never possible, are the same number and different evidence.
`block_capable` is recorded on each firing row so the two can be told apart.

It is **written at firing time, never inferred from `runtime` at read time.**
Inference bakes today's host behavior into the reader, so a host that gains or
loses a blocking hook would silently rewrite the meaning of every historical
row. Capability is also per-firing rather than per-runtime: a host may refuse
on a content-signal match and merely surface a path-proximity match.

- `firings_block_capable`: the firing could have refused the action.
- `firings_advisory`: it could not; injection was the only channel.
- `firings_block_unknown`: the row predates the field. Not advisory. Reading
  it as "could not block" understates a host that could.
- `all_firings_advisory`: true only when every firing in the window is known
  advisory. One unknown row makes the universal claim unsayable, and the field
  is then `false`, meaning *cannot say* rather than *some firing could block*.

These three count **scar-firings**, the same unit as `total_firings`, and sum
to it. They are printed beside it, and counting log rows instead would put two
units in one sentence and read as though the remainder were known.

The writer's default is advisory. An adapter that forgets to declare capability
therefore understates the claim, never inflates it.

> `0 violations` in an all-advisory window measures what the agent did. It says
> nothing about what it was prevented from doing, because nothing could prevent
> anything.

### 9.6 Context size is recorded, not yet interpreted

`context_bytes` on a firing row is the size of the host's transcript file at
the moment of the firing. The unit is **bytes, not tokens**: it is a proxy for
how much conversation was already in play, and it is the only such signal a
supported host hands us.

The key is **omitted** when the host supplies nothing. Not zero, which would
claim the context was empty, and not `null`, which a careless consumer coerces
to zero anyway.

`firings_context_known` and `firings_context_unknown` report the population
rate, in scar-firings, summing to `total_firings`. They exist because whether a
given host supplies a transcript path on the injection hook is not knowable in
advance, and a field that silently never populates is a blind column rather
than a measurement. Check the population rate before drawing any conclusion
from the values.

Omission alone cannot say *why* a key is missing, so every firing row also
carries `absent_keys`: the per-call keys the writer looked for and the host did
not supply on this call (`edit_id`, `context_bytes`, `session_key`, in that
order; a verdict row never declares `context_bytes`). It is always written, `[]` when nothing is absent. A key listed
there is a fact about the host. A key missing from a row that has no
`absent_keys` at all means the row predates the field, the same rule as `armed_ids`.
Windsurf's payload carries no per-call id and no transcript path (its
`execution_id` is one agent turn, which can make several edits), so its rows
list both, and carry a `session_key` from `trajectory_id` when the payload has
one. Those rows count as `verdicts_unplaceable` and
`firings_context_unknown`, never as joined.

`session_key` says which conversation a call belongs to, so firings and
verdicts can be joined per session. It is the lowercase hex sha256 (64
characters) of `scar-session-v1`, a NUL byte, the runtime name (`claude-code`,
`codex` or `windsurf`), another NUL byte and the host's raw id, encoded as
UTF-8. The raw id is `session_id` for Claude Code and Codex and `trajectory_id`
for Windsurf. The prefix is fixed and public and there is no secret salt: the
key is a join column, not a secret, and anyone who holds the raw id can
recompute it. The host's raw session id is never written to Scar's state:
not to the firing log, and not to any other file or file name under the state
directory. Only a non-empty
string counts as an id; otherwise the key is omitted and `session_key` is
listed in `absent_keys`. It is never `null`, never the hash of an empty string
and never the hash of a placeholder. A row with neither the key nor the
`absent_keys` entry predates the field. A different preimage would need a new
prefix, so equal keys always mean equal inputs.

Per-session state that is not a log row takes its identity from the same key,
under a format version. Windsurf's block-once memory keys on
`s1:<session_key>|<scar id>|<target>`, and the stop drafter's once-per-session
marker is `drafted-s1-<session_key>`; the drafter log row carries `session_key`
and `absent_keys` like a firing row. A call with no session key files that state
under one shared `no-session` bucket, so id-less calls share one block-once
memory and one marker, as they always did. The bucket is a constant, never the
raw id and never the hash of a placeholder, and it cannot equal a real key
because it is not 64 hex characters.

The version is what makes a cleanup safe. Scar 0.41 and earlier wrote these
names with no format version, under the raw id, so a name with no format version
is exactly what a sweep may remove, and a name with any version (`s1`, or one
a newer scar writes) is never touched; a plugin install and a global install can
share one state directory at different versions. Data written before this rule
is removed by the writer that owns the file, with no `scar gc` and no user
action. On a Stop, the stop drafter removes the `session` field from old
`drafter-log.jsonl` rows (every other byte of the log is kept, and nothing is
added in its place) and deletes the `drafted-*` markers with no format version,
once. It then writes a `drafted-s1-migrated` marker so later Stops do not read
the log again; `scar gc` expires that marker with the others after 7 days, which
re-sweeps a state directory an older scar kept writing into. Each marker is
deleted on its own, so one that cannot be deleted is reported once and the rest
still go. A failure is recorded by exception type and a fixed message, never the
exception text, which carries the path. Steady state costs two stats per Stop.
Windsurf drops block-once entries with no format version the next time it loads
its state. After upgrading, a scar that already blocked once in a live Windsurf
conversation may block once more, and a live session may see the stop drafter's
authorship prompt once more (it is shown to the agent).

Every row writer requires this declaration. An adapter for a new host cannot
write a row without stating what its host supplies, so a forgotten key can no
longer look like a host that had nothing to give.

Nothing reads `context_bytes` to make a decision, and no claim is derived from
it here. The analysis that will read it is pre-registered separately and is
gated on a real distribution existing first: buckets chosen after seeing a
result are how a result gets laundered into a finding.

`stats --since` / `--until` filter records **before** any metric is computed,
so every number is window-scoped by the same code that computes it unwindowed.
Timestamps in the firing log are **naive local time** (read through `scar.clock`,
the one owner of the wall clock), and the
bounds are interpreted in that same frame. A window is therefore local-time,
never UTC. A bare date means `00:00:00` as `--since` and the END of that day as
`--until`, so `--since D --until D` is the whole of day D. Records whose `ts` is
missing, non-string, unparseable, or not comparable to the bounds are excluded
and reported in `window.excluded_undated`: a windowed total that silently
dropped rows would look cleaner than the data is.

A window also leaves out the gc rollup (§9.18), which holds totals that cannot
be split by date. Nothing is pro-rated. When the window could overlap the rows a
rollup was built from, `rollup.left_out` and `rollup.left_out_violations` say how
many firings and violations are missing, and `rollup.firings` is 0. A rollup
that holds an undated row can overlap any window. A violation still in the log
whose firing was trimmed reads as unmatched in a windowed view.

`draft-check --json` prints exactly one object on every path and always exits
0 (advisory, #117). The guaranteed keys of §9.3 describe the paths that
analyzed something. When nothing was analyzed the object is a **skip object**:
it carries `triggered` and `reason` only, and the four signal counts are
absent. `triggered` there is `null`, not `false` (§9.2: no verdict was
computed, so none is reported). `reason` is a string, present only when
something stopped the nudge:

| `reason` | Meaning | Other keys |
|---|---|---|
| `not_git_repo` | not inside a git repo, or git is unusable here (not installed, not runnable) | `triggered` is `null`, no counts |
| `throttled` | run with `--from-hook` inside the one-hour throttle window | `triggered` is `null`, no counts |
| `no_store` | a verdict was computed and it triggered, but there is no `.scars/` to write a candidate into | the real `triggered` (true) and the counts, no `message` |
| `error` | an internal failure, recorded in the hook-failure log | `triggered` is `null` and no counts if it failed before analysis; the real `triggered` and counts if it failed after (no `message`) |

A consumer branches on `reason` being absent, never on empty stdout. `message`
is present only on `triggered: true` with a store; there is no message to
carry otherwise. Without `--json` a skipped path prints nothing.

`reanchor --json` lists proposals; `reanchor --apply --id N --json` emits the
result of the apply (`fixed`, `skipped`, `refused`). `--apply` records
who ran it and is advisory: only a signed scar needs a presence touch, and
CI is simply not given the flag. `orphan --json` covers the list, `--apply` and
`--fix-renames`: `orphan --apply --id N --json` emits `orphaned` (true),
`scar_id`, `path` and `reason`.

On every refusal of a command that has a machine flag (`--json`, or
`--review-queue` for `lint`), the machine channel carries the refusal:
`{"error": "<message>"}` on stdout (the plain message for `--review-queue`),
the same non-zero exit code the human output uses, and nothing on stderr. That
covers a missing `.scars/`, git unavailable, a required argument left out
(`check` with no path and no `--diff`, `--apply` without `--id`), an id that is
not eligible, a refused transition, and a bad `stats` window (`--since` /
`--until` not a date, or `--since` after `--until`; a person still reads those
two on stderr). The guaranteed keys above are those of a successful run, so a
consumer checks for `error` first. `draft-check` is the exception: it never
refuses. It is advisory, always exits 0, and reports a skip as a `reason`
object (see the `draft-check` paragraph under §9.3 and §9.1). A diagnostic line a command writes to stderr
on an exit-0 path (`output.diagnostic`) is neither output nor a refusal:
consumers ignore stderr, and stdout carries the contract. A lint gate that refuses (exit 1, §9.3 `gates_refused`) states its verdict in that object, or for `--review-queue` as a row in the markdown, and writes nothing to stderr on the machine channel.

### 9.7 A demotion says why

A scar rendered as a one-liner was demoted for one of two reasons, and they are
opposite evidence. A **path-only** demotion means the anchor proved the file
was in scope and nothing in the edit matched: a near miss. A **cooldown**
demotion means the edit content matched (a pattern hit, a symbol the edit
names, a command matched) and the full body was withheld only because it had been shown
in the last four hours: a hit we chose not to repeat.

`demoted_ids` lists both in one field. `demotion_reasons` records which is
which, keyed by `str(scar_id)` because JSON keys are strings, with the values
`path-only` and `cooldown`. Nothing injected changes; this is recording only.

The key is always written. `{}` means nothing on the row was demoted. A
**missing** key means the row predates the field, and every demotion on such a
row counts as `demotions_reason_unknown`. It is never read as path-only, which
is the flattering reading for a precision measure.

- `demotions_path_only`, `demotions_cooldown`, `demotions_reason_unknown` sum
  to `demotions`.

> A repo whose demotions are mostly cooldown suppressions of strong matches
> and one whose demotions are mostly path-only noise have different precision
> stories. Before this field they reported identically.

### 9.8 The census is taken before the cut

`count` on a firing row is the injected list, and the injected list is capped
at `top_k` (default 3). It has been `min(matched, top_k)` for as long as the
cap has existed, so the number of scars that actually applied to one edit was
never recoverable from the log.

`matched` records what `_match_target` returned before `_select_top` truncated
it: `{"total": n, "content": c, "path_only": p}` with `content + path_only ==
total`. `content` matched the edit itself (a pattern hit, a symbol the edit
names, a command matched). `path_only` matched nothing but the file's location.
The split is the same one the fatigue budget uses to tier, counted before it
cuts.

A symbol anchor yields one of two `matched_by` kinds. `symbol` means the file
on disk defines the symbol and the edited text names it as a whole word (the
innermost name, so `src/a.py::Store.save` looks for `save`); it is a content
signal. `symbol_file` means the file defines the symbol but the edited text
never names it; it counts as `path_only`, like a path anchor. The hook sees the
new text without line numbers, so a name mention is the strongest proof
available that the edit touched the symbol.

The key is written by every shipped writer (edit, command, Codex, Cascade). It
is **omitted** by a writer that did not count, never zeroed: zeros would claim
the edit was observed and matched nothing.

- `census_known` / `census_unknown` count **firing rows** (one edit on one
  file), not scar-firings. A row without `matched` is unknown, never a 1.
- `cofires_per_edit` is the mean of `matched.total` over known rows. It is the
  leading indicator for the compliance cliff: two anchored lessons applying to
  one edit and pulling in different directions. If it sits near 1 almost
  always, a clean violation rate is partly structural rather than earned.
- `edits_multi_fire` counts known rows with `matched.total >= 2`.
- `path_only_ratio` is `sum(path_only) / sum(total)` over known rows. It is a
  **proxy** for the false-anchor rate and is labelled as one wherever it
  renders. The true rate needs ground truth about whether a scar applied,
  which nothing here produces.

Both ratios are `null`, not `0`, when no row carries a census. A zero would
read as "no co-fires" and "no path-only noise", both flattering.

### 9.9 An edit denominator counts edits

`anchor_kind` on a firing row is `"edit"` or `"command"`: which runtime path
produced it. Both paths share one writer and one row shape, so before this
field the only thing separating them was free text in `target`, and every
command firing was counted as an observed edit.

That direction is always flattering. The command path returns early when
nothing matches, so it can never contribute a zero-hit row, and it only ever
adds to the numerator of `injection_rate`. A command match is also
content-signal by construction (a command is never matched against a path), so
each one drags `path_only_ratio` toward zero and `cofires_per_edit` toward one.

`edits_observed`, `injection_rate`, `cofires_per_edit`, `path_only_ratio` and
`edits_multi_fire` are therefore computed over `anchor_kind: "edit"` rows only.
Command rows are counted in `command_firings` and excluded from those.

The key is **omitted**, never defaulted. A MISSING `anchor_kind` means the row
predates the field, which is not the same fact as `"edit"` and must never be
read as one. Such rows are counted in `firings_kind_unknown` and are excluded
from **both** sides, the same way `armed_unknown` and
`demotions_reason_unknown` are. A log written entirely before the field
therefore reports `edits_observed: 0` and `injection_rate: null`: refused,
per §9.2, not a rate over an empty denominator.

Per-scar firing counts are unaffected. A scar that fired on a command fired, and
`counts`, `per_scar` and `total_firings` include it. Command rows are also left
out of the armed denominator and the verdict figures (§9.3, "Which firings can
be judged").

`instrument_disconnected` also stays unaffected: it asks whether the precheck
hook recorded **anything**, so command rows and kind-unknown rows answer it
just as well as edit rows do.

`matched_by` on a firing row says which anchor kinds matched each scar that
fired, keyed by the scar id as a string, kinds in rank order:
`{"24": ["path", "symbol"], "1": ["content_pattern"]}`. `scar_ids` says that a
scar fired and `matched` is a census for the whole edit; neither says what a
given scar matched on. The kinds are opaque strings copied from the matcher, so
a new anchor kind appears here without a format change.

Every scar that fired has a non-empty list. The key is **omitted**, never
emptied, when a writer has no match objects in hand, and a MISSING `matched_by`
means the row predates the field, never "no kinds". Readers must not treat its
absence as a value.

### 9.10 Install detection

`scar hook install` and `scar skill install` without `--runtime` detect hosts (claude, codex, windsurf, cursor, opencode) by config directory or binary on PATH, and resolve for each the channel that already serves it: `settings` (Scar's own entries in the host's hook file), `plugin` (the scar marketplace plugin installed and not disabled), or `none`. windsurf is repo-scoped: its hooks file is written into the working repo, so the binary on PATH counts only when that repo is inside a git repository. On a terminal, one question per present, wirable, unserved host, default no. Without a terminal, exactly one such host is installed; zero or several means the commands are printed and nothing is written. Zero detected hosts says so, rather than naming the plugin. `--all` wires every such host. `--runtime claude` on a Claude Code already served by the plugin refuses unless `--force`. `--all` and `--force` apply to `install` only, and `--force` applies to `--runtime claude` only. A missing or unreadable plugin registry never counts as `plugin`.

Two rules differ for the skill kind. windsurf is not repo-scoped there: its global skills live under home (`~/.codeium/windsurf/skills`), so the binary on PATH counts on its own, with no git-repo guard. And `scar skill install --runtime <host>` refuses, exit 1, when detection does not find that host on the machine, rather than creating a skill directory nothing reads. Every destination resolves through the same home the detection pass used, and the Codex destination honours `$CODEX_HOME`, so a reported success always names a directory the detected host actually reads.

### 9.11 Violation evidence is captured at match time

Claude Code, Codex, and Windsurf use one verdict writer. New verdict rows
carry `violation_evidence`, keyed by the string scar id, alongside the existing
`violation_ids`. Each violated scar contributes one bounded `summary-v1`
object describing its first regex match on that edited target:

| Field | Meaning |
|---|---|
| `format` | `summary-v1`; consumers must not interpret an unknown format as this one |
| `pattern_sha256` | SHA-256 of the exact violation regex used at capture time |
| `match_sha256` | SHA-256 of the full matched substring, even when it falls outside the display excerpt |
| `excerpt_sha256` | SHA-256 of the same at-most-120-character line prefix used for display |
| `line`, `column` | 1-based character position of the match start in the adapter's scanned edit buffer |
| `match_chars`, `excerpt_chars` | Character lengths, not byte lengths; zero-length regex matches are valid |
| `excerpt_truncated` | Whether that line in the scanned buffer exceeded 120 characters |

The evidence is derived from the same regex match as the verdict, not from a
second search on a truncated excerpt or a later read of the target. The matcher
scans at most the first 65,536 characters, as before. Positions describe that
buffer, **not file line numbers**: adapters combine edits or patch additions,
and may insert joining whitespace. Truncation describes only the captured
buffer, not text beyond the scan cap. Digests use UTF-8 with `surrogatepass`
for lone surrogate characters accepted from JSON payloads.

**Privacy tradeoff:** no edited text or regex text is persisted in the summary.
The display excerpt can contain credentials, and limiting it to 120 characters
is not redaction. This implementation deliberately chooses structured summaries
instead of claiming an incomplete secret filter makes arbitrary source safe.
Hashes are not encryption or anonymization: low-entropy values can be guessed
and compared. The machine-global log still contains repository and target paths;
it remains sensitive local state and must not be published unreviewed.

**Audit limit:** a reviewer with an independently retained edit and regex can
compare their hashes and positions with the captured summary. A summary alone
cannot recover the source or decide whether a match was a real violation, a
quoted example, or another false positive. `violation_evidence_summarized`
therefore never means "adjudicated" or "confirmed violation". Stats report the
summarized and unknown counts separately, with this limitation in human output.

Clean observed verdicts carry an empty evidence object. Legacy rows without
evidence remain unknown for every recorded violation; missing or malformed
per-scar entries are also unknown. Reads never backfill from present-day code,
Git history, or current scar definitions. Old rows and existing violation counts
remain unchanged. Codex multi-file edits retain a separate verdict and evidence
map for each target. Files under `.scars/` remain eligible for matching other
scars; there is no blanket directory exclusion. Logging remains best-effort:
failure to append cannot block an edit, and a failed write does not claim that
evidence was recorded.

### 9.12 The compliance result is computed by `stats`

`stats.compliance` is the published enforcement result, computed by the same
code that computes every other `stats` field, over the same filtered records.
The keys are additive; no existing key changed.

| Key | Meaning |
|---|---|
| `F` | Armed firings: the sum of `armed_ids` over the filtered rows that can be judged, so never a command row (§9.3; same count as `armed_firings`) |
| `V` | Violations that followed an armed firing (definition below) |
| `rate` | `V / F`, rounded to 3 places; **`null` when `F` is 0, never 0** |
| `violations_unmatched` | Violations excluded from `V` because no earlier armed firing of that scar on that target is in the filtered records. Retrieval misses, reported apart, never dropped |
| `verdicts_expected` | Same as `stats.verdicts_expected` |
| `verdicts_observed` | Same as `stats.verdicts_observed` |
| `verdicts_resolved` | Expected verdicts that were observed (joined on `edit_id`) |
| `verdict_completeness` | `verdicts_resolved / verdicts_expected`; `null` when nothing was expected. Resolved, not observed, so a verdict that joins to nothing cannot push it past 1 |
| `top_scar` | The scar with the largest `F`: `repo`, `id`, `share` (its share of `F`), and `F`, `V`, `rate` **with that scar excluded**. All six fields are `null` when `F` is 0, and `rate` is `null` when the excluded `F` is 0 |

**Definition of V.** A violation row counts toward `V` when the violated scar
has an armed firing (`armed_ids` on the firing row itself, never today's
`.scars/`) on the same `target` at or before the violation's `ts`. This is
"fired, then violated". A violation with no such firing is a retrieval miss
(`retrieval_misses`), and counting it in `V` would let a retrieval failure
inflate an enforcement rate. Rows that predate `armed_ids` place no armed
firing, so a window made only of such rows has `F` 0 and a `null` rate.

**Top scar ties** go to the lowest `id`, then the lexicographically lowest
`repo`. A scar is identified by `(repo, id)`, because ids are per-repo.

**No threshold is a parameter.** `stats` always reports the top scar's share and
the excluded figures. What counts as dominant, and what completeness is enough,
belongs to a pre-registration written before the data is read.

**Scope.** `--repo PATH` (repeatable) restricts the records to a set of
repositories before any metric runs, exactly like `--since`/`--until`. Paths
resolve the way the hook stamps a record (the enclosing `.scars/` root, else the
resolved path). A path with no records is not an error: the block reports zeros
and nulls. `--repo` and `--all-repos` are mutually exclusive. The output is one
block with `repo_set: true`, `repos` (the selected repo keys), `total_firings`,
`last_fired`, `compliance`, the fields of §9.19 and `window` when given. `F`,
`V` and the verdict counts are summed and the rate is computed once from the
sums; per-repo rates are never averaged. `--all-repos` carries one `compliance`
block per repo group.

**`injection_rate` is coverage, not a retrieval rate.** It is the share of
observed edits where any scar fired. It does not say whether the right scar was
shown, and it must not be given a retrieval threshold.

### 9.13 Enforcement

`tests/test_json_contract.py` asserts every guaranteed key above against live
command output, and asserts the nullable semantics of §9.2. A guarantee no
test enforces is an untestable assertion, and untestable assertions are the
ones that reach `main` wrong.

### 9.14 Pinning the store and asking about a directory

`scar --root DIR <command>` answers from `<DIR>/.scars` and from nowhere else.
`DIR` is resolved once (symlinks followed, `~` expanded). It never searches
upward, never looks at the working directory, and does not need a `.git`. A
`DIR` that is a file, is missing, or has no `.scars/` is refused with
`no .scars/ directory at <DIR> (--root pins the store and never searches)`.

An empty or blank `DIR`, an unknown `~user`, a NUL byte, and a
second `--root` are refused too: the empty string never means the working
directory, and `scar --root A --root B ...` exits 2 with
"--root was given more than once". `<DIR>/.scars` must itself resolve inside `DIR`, and every scar file
and candidate directly under it must resolve inside that store directory: a
store directory that is a symlink to another repository's, or a scar file that
is a symlink to a file elsewhere, refuses the whole command and names the
entry. A symlink between two files of the same store is fine. A path argument
that cannot be resolved at all (a NUL byte) is refused as
`path <raw> cannot be resolved, refused under --root <r>`. Without `--root` none
of this applies.

On a case-insensitive filesystem the root is compared as spelled after
resolution, so a path that spells the root with different letter case is refused
as outside `--root`. That is existing behavior and this section does not change
it.

The option exists only before the subcommand: `scar --root DIR check src/`.
`scar check --root DIR` and `scar check src/ --root=DIR` exit 2 with argparse's
"unrecognized arguments", so a misplaced flag is never silently ignored. A host
probes for support with `scar --help` containing `--root`; an older scar given
`--root` also exits 2.

Commands that cannot honor a pinned store exit 2 when given `--root`: `init`,
`harvest`, `hook`, `skill`, `agent`, `mcp`, `cascade-hook` and `draft-check`.
A command added later refuses until it opts in. `stats --root DIR` with
`--repo` or `--all-repos` is refused (exit 1), because those select
repositories from the firing log and `--root` selects one store.

Every path a command takes (`check` paths and the targets inside `--diff`,
`why`, `brief --paths`, `inject --path` and the targets inside `inject --diff`)
must resolve inside the root. A relative path is joined to the root, not to the
working directory. `..`, a symlink that leaves the root, and an absolute path
elsewhere are refused as a whole command, whatever the argument order:
`path <raw> resolves to <q>, outside --root <r>`. Where the diff file lives and
`--content` are not paths in this sense and are not guarded. A store nested
inside the root (`sub/.scars`) is ignored: the root's store answers.

Exit codes: 0 success, 1 refusal, 2 misuse (argparse). Under `--json` a refusal
is `{"error": "<message>"}` on stdout; `brief` and `inject` print it on stderr
because their stdout is a prompt block or hook JSON. `--root` and `--overlap`
add no keys to any payload. Without `--root` every command chooses its store
exactly as before.

`scar check --overlap P` treats each path as a directory query. A path anchor
matches when it equals `P`, lies inside `P`, or is an ancestor of `P`; `.` or an
empty `P` matches every path anchor. With anchors `src/a.py`, `src` and
`srcx/a.py`, the query `src` hits the first two and misses `srcx/a.py`, and the
query `src/a.py` hits `src`. Only path anchors are widened; pattern and
symbol anchors behave as in plain `check`, so `--overlap` never drops a plain-check hit. It reads the same
statuses as plain `check` (active and challenged; archived scars and candidates
stay out). `--overlap` with `--diff` is refused (exit 1). `--top-k` defaults to
all matches in overlap mode and to 10 otherwise; an explicit value is honored.
A host probes for it with `scar check --help` containing `--overlap`. `brief`
uses the same predicate.

The descendant direction (anchor inside the query) needs a `/` boundary. The
ancestor direction is the long-standing prefix rule: there is no `/` boundary,
so anchor `src/a` also covers `src/ab.py`. That is existing behavior, shared
with orphan detection and injection, and this section does not change it.

### 9.15 Near misses are recorded in their own file

In a repository that opts in (10.6), the Claude Code and Codex Bash hooks
record a summary of a check in `near-miss.jsonl` in the machine state folder.
This runs before Bash executes. It records an attempt to check something,
without claiming the command succeeded or the agent followed the advice.
Windsurf and the hosts' own read and search tools are outside this measurement.

The hook considers the last 500 lines of the firing log. A check has to follow
a match in the same repository and the same session (`session_key`), within
30 minutes inclusive. A missing session key disables capture. A match that
has scrolled past those lines is invisible. For each configured scar the hook
uses the latest prior showing in `scar_ids` or valid withheld match in `holdout`
(§9.17). One-line reminders and unarmed scars qualify. Only rows marked
as edits or commands qualify. Repeat deliveries of one call id cannot reset
the window. The hook excludes its own firing even without an id, but it
cannot distinguish two deliveries without ids from two separate calls.
Separate calls can be zero seconds apart.

At most one row per observed scar is written on each hook invocation. The
grades use the scar's current anchors and violation rule.

- `area_check` requires an explicit path argument overlapping a path anchor
  under the directory rule of 9.14. Search commands are `rg`, `grep`, `git grep`,
  `find` and `fd`. Read commands are `cat`, `head`, `tail`, `sed -n` and `less`.
  The Scar commands are `scar check`, `scar inject --path` and `scar lint`
  with an explicit root (`scar --root . lint`). A bare `scar lint` has no
  explicit path. A pinned `--root` must name this repository. It is the base
  for relative paths in `check` and `inject`. Without a pin, the base is the
  working directory. Only the first simple command on the first line is checked
  for paths. The hook preserves argument boundaries and recognizes scripts
  passed to `bash`, `sh` and `zsh` with `-c` or `-lc`. It compares paths
  without running anything, expanding globs or resolving
  symlinks. Other wrappers and complex shell syntax can go unrecognized.
- `echo` means the command text contains the literal source of a pattern
  anchor or violation rule. This grade wins if both apply. An otherwise
  unlisted command can produce an echo with class `other`. A command with
  unreadable quoting or more than 65,536 characters (the anchor scan limit)
  is `unparsed`. The hook skips it without grading a truncated prefix.

The file is separate from the firing log. No firing count, cooldown, review or
`scar stats` figure includes it. The firing-log reader drops a `kind: near_miss`
row even if one is found there. Nothing in Scar reads it for any decision.
Capture errors leave the hook output and exit code unchanged. The hook failure
log records an unexpected error with a fixed message.

A row is one JSON object with a closed set of fields and no others:
`kind: near_miss`, `ts`, `repo`, `session_key` (the hashed key of 9.6),
`scar_id`, `grade` (`area_check` or `echo`), `seconds_since_firing`,
`firing_arm`, `command_class` (`search`, `read`, `scar`, `other` or
`unparsed`), `path_overlap_count` (a count, never a path) and `absent_keys`.
This file contains no command text and no hash of one. Existing firing and
candidate logs can independently record a matching command as their `target`.
The same earlier event supplies both `seconds_since_firing` and `firing_arm`.
The arm is `treated`, `held_out` or `none` for a known nonexperimental showing.
The writer lists `firing_arm` in `absent_keys` when the old row lacks the field
or deliveries disagree. A later call wins a same-second tie.
Without a usable state folder it creates nothing. `scar gc` does not truncate
this file yet.

### 9.16 Did the edit introduce the match?

Each new precheck row has a `violation_origin` object keyed by string scar id.
The rule must match the proposed edit on this file. Its evidence is either a
showing in `scar_ids` and `armed_ids` or a valid `held_out` entry with `armed`
true in `holdout` (§9.17). An edit without a qualifying match, a zero-hit row and a command
all carry `{}`. Older rows lack the field. A precheck describes a proposal.
Only an observed verdict contributes to the statistics below.

For each rule Scar compares all distinct full matches within the first
65,536 characters on each side. Matching is case-insensitive. Comparison
uses the exact text of each match, including its case and whitespace.

- `introduced` means at least one match was absent from the prior sample.
- `inherited` means every match already existed in that sample. Repeating
  the same match any number of times still counts as inherited.
- `unknown` means the prior text was unavailable or unreadable.

For example, changing a comment next to `sleep(3)` leaves a match for
`sleep(3)` inherited. Adding a distinct matching `sleep(2)` in the same
edit makes the result introduced. The label cannot identify the original
author or tell how many occurrences were added.

| Host and tool | Proposed text | Prior sample at precheck |
| --- | --- | --- |
| Claude Code `Edit` | `new_string` | `old_string` |
| Claude Code `MultiEdit` | New strings in order, joined with a space | Old strings joined the same way. A missing or invalid `old_string` makes the prior unknown |
| Claude Code `Write` | `content` | Destination file on disk |
| Codex `apply_patch` | Added lines per destination | Destination file on disk. A move uses the destination's own prior. Deletes and move sources have no entry |
| Claude Code `NotebookEdit` | `new_source` | Unknown |
| Windsurf `pre_write_code` | Proposed edits | Unknown |

A confirmed new file has empty prior text. Scar reads the prior sample only
after a proposed match. A failed read gives `unknown`. The classifier compares
SHA-256 digests in memory and saves only the label. It adds no source text,
regular expressions or fingerprints to the log. Verdict summaries (§9.11),
hook output, blocking and exit codes stay unchanged. A classifier failure
leaves an empty map.

New verdict rows carry `violation_origin_version: 1`. After the usual
deduplication and filters, `scar stats --json` counts each observed violation
once in `violation_origin.per_scar`. Each entry has `repo`, integer `id` and
four integer counts, `introduced`, `inherited`, `unknown` and `unjoined`.
Repeated `--repo` selections keep repositories separate. With `--all-repos`
each repository group has its own block. Older verdicts are excluded even in
mixed logs. A legacy-only log yields `per_scar: []`.

A label requires a unique edit precheck for the same repository, `runtime`,
nonempty `edit_id`, exact `target` and scar. Conflicting `session_key` values
or disagreeing deliveries prevent attribution. A missing or ambiguous link
counts as `unjoined`. This includes a verdict whose precheck falls outside the
window and a Windsurf verdict without an edit id. A Codex patch may produce
two verdicts sharing one edit id with a reminder for just one file. The
second file gets no label from the first. Both violations count here even
when only one qualifies for `compliance.V` under §9.12.

### 9.17 Optional reminder experiments

An entry in `experiments.holdout[]` (§10.6) asks how often an agent checks
the same area when an automatic reminder is withheld. The feature starts
off. No command starts a study or chooses a decision threshold.

For `assign: "v1"`, encode the following fields as UTF-8. Use a single zero
byte at each `\0` and a base-10 scar id without padding. `session_key` is
the existing lowercase hex value from §9.6, including the host namespace.

```text
input = "scar-holdout-v1\0" + experiment + "\0" + session_key + "\0" + str(scar_id)
draw = int.from_bytes(sha256(input).digest()[:8], "big")
held_out = draw < floor(share * 2**64)
```

The remaining sessions are `treated`. With no session key the usual reminder
is delivered and the row says `unassigned`. The call id, target and clock
never decide a group. Keep the share and plan fixed for one experiment id.
Use a new id when changing either. Replay uses the recorded settings.

Claude Code and Codex apply the decision after ranking and the normal cap
on edits and commands. A held-out slot stays empty. Neither the reminder
nor its contribution to the displayed total reaches the agent. A withheld
match cannot start the four-hour cooldown. In Windsurf only a would-be
block qualifies. UI-only lines remain outside the study. **Withholding a
block allows the action to proceed.** Post-action warnings and verdicts
remain enabled for both groups. A later warning cannot prevent that action.
All manual lookups, including `scar inject`, `scar why` and MCP, remain
available and write no firing row.

Each precheck records `holdout` keyed by string scar id. Each value contains
`experiment`, `arm`, `share`, `assign`, `prereg_sha256` and a boolean `armed`
indicating whether a selected rule carried a violation pattern. The map adds
no raw session id, command or source. An empty map means no experiment
applied. An absent map leaves the group unknown. Withheld ids stay out of
`scar_ids`, `armed_ids`, `matched_by`, demotions and `count`. A withheld-only
row has `verdict_expected: false`, as does every command row. The pre-cap `matched` census still records
the match. A subsequent violation can have an origin under §9.16.

An edit with every match withheld contributes one observed edit and zero
showings. It cannot establish that zero-hit logging is on. With one shown
edit, one withheld edit and a true zero-hit edit, `injection_rate` is 1/3.
Without a true zero-hit row it stays null. `command_firings` counts command
rows, including a withheld one. `compliance.F` counts shown armed firings that
can be judged (§9.3). The target-based definition of `compliance.V` in §9.12 is unchanged.
With no earlier showing on the target, a violation after withholding can
increase `retrieval_misses` even though the matcher found the rule.

In `scar stats --json`, `holdout.active` means that the selected records
identify at least one study. Disabling a study preserves its history.
`holdout.per_scar` has one entry per `repo`, `experiment` and integer `id`.
Repeated `--repo` selections keep the entries separate.

| Field | Meaning |
| --- | --- |
| `arms.treated`, `arms.held_out` | `F` counts armed matches in that group. `V` counts subsequent observed violations of that scar in that session. |
| `unassigned` | Separate `F` and `V`. With no session, a verdict requires the same runtime, call id and exact target. |
| `arm_unknown` | Armed history with no identifiable group, including old rows and contradictory deliveries. Old history for a scar can appear beside multiple studies. Do not add those unknown counts together. |
| `assign`, `share` | Recorded version and fraction withheld. A disagreement makes the corresponding value null. |
| `prereg_sha256` | Sorted distinct valid plan fingerprints across the experiment in this repository. |
| `prereg_ok` | False for a missing or inconsistent pin or a supplied file that differs. A consistent pin alone is unverified (null). True requires matching bytes supplied with `--prereg-file PATH`. |

Use the first delivery's time for `--since` and `--until`. Multiple Codex
deliveries for the same repository, runtime, session, call and target count
once even if a later reminder was shorter. Conflicting deliveries give no
group credit. Windsurf records a suppressed block separately from a real
block using `s1:h|<bucket>|<id>|<target>`. A repeat for the same study,
session, scar and target counts once even if the retry state has expired.

Each violation counts at most once. It needs an earlier in-window armed
match for the same repository, runtime, session and scar in an unambiguous
study and group. Log order resolves same-second ties. No match outside the
window supplies group evidence. Only the explicitly named plan file is
read. Paths from log data are never opened for verification.

Active reports include `holdout.limits`. Counts are descriptive. A study
of one-line reminders cannot establish an effect for full bodies, manual
lookups or other hosts. Post-action warnings can influence later checks.
A study can stop counting at the first violation while keeping the raw
observations available. Scar makes no automatic decision from these counts.

### 9.18 `scar gc` trims rows and keeps their counts

`scar gc --max-firings N` keeps the newest N lines of `firing-log.jsonl`. Before
dropping the rest it adds what they counted to one **rollup row** per repo at the
head of the same file (#544). The file is replaced once, atomically, so a firing
is counted in the rows or in the rollup, never both and never neither. Running
gc changes none of these, in any unwindowed scope: `per_scar`, `total_firings`,
`last_fired`, `armed_firings`, `armed_unknown`, `most_fired`, `never_fired`,
`advisories`, and `compliance` `F`, `V`, `rate`, `violations_unmatched` and
`top_scar`. Rollup rows are not lines of the log: they do not count toward
`--max-firings` or `dropped_firings`, and a run with nothing to trim writes
nothing. `candidate-activity.jsonl` is only trimmed.

**Firings trimmed by an earlier version of Scar are not recoverable.**
`counted_since` says how far back a count goes.

A rollup row is a closed set of fields:

| Field | Value |
|---|---|
| `kind` | `"rollup"`, always the first key. No reader takes the row for a firing |
| `version` | `1` |
| `repo` | the rows' `repo`, or `"(unknown)"` for rows without one |
| `counted_since`, `through` | oldest and newest dated row folded, or `null` |
| `undated_rows` | folded rows no window can place |
| `last_fired` | newest folded firing, or `null` |
| `scars` | by id: `count`, `command_count`, `undated`, `armed_firings`, `armed_unknown`, `violations`, `violations_unmatched`, `counted_since`, `last_fired` |
| `targets` | target path, then scar id: `[first firing, first armed firing]`, each a `ts` or `null`. A violation still in the log joins to these |
| `seen` | SHA-256 of the identity of a folded tool call whose second delivery (#250) is still in the log, so it is not counted again |

It holds repo paths, target paths, ids, counts, timestamps and those digests. The
target of a command firing is the command text and is never kept. A row from
before `anchor_kind` is kept as a target only when it has no whitespace or starts
with the repo path. `targets` grows with the number of distinct (scar, file)
pairs ever trimmed.

A violation that gc folds is judged then, against the whole log and the earlier
rollup.

**What the rollup does not cover.** Demotions, the census and its ratios,
`edits_observed`, `injection_rate`, `retrieval_misses`, verdict counts and
completeness, evidence counts, block capability, context counts, the health
fields, `violation_origin` and `holdout` are computed from the rows still in the
log. A trim therefore removes trimmed sessions from a reminder experiment
(§9.17). `rollup.firings` says how much of `total_firings` those measures do not
cover. `instrument_disconnected` stays `false` when every violation in the log
has an earlier firing, in the log or the rollup.

`review_after_firings` adds a rollup count to a lifetime count. Since a revision
it adds it only when every trimmed firing falls on one side; otherwise the count
is a floor and `firing_review[].folded_unplaced` says how many could not be
placed.

**A rollup row this version cannot read** (a later `version`, or damaged) is left
as it is. `gc` then trims nothing (`rollup_unreadable`), and `stats` reports it
in `rollup.unreadable`: its counts are missing from that output.

**Concurrency.** Hooks append without a lock. gc re-reads when the file changed
before the swap, and writes nothing if it never holds still (`log_busy`). A row
appended between the last check and the swap is still lost. A second delivery of
one call appended after gc folded the first is counted again.

**Older versions of Scar** ignore the row in `stats` counts, so they report the
rows still in the log. `--all-repos` can list a repo with zero firings, and a
window counts the row in `excluded_undated`. An older `scar gc` drops it.

### 9.19 A repository set reports per-scar and stage counts

The `--repo` view (§9.12) also carries `per_scar`, every key the default view
prints about stages and health, and `per_repo` (#568). Each repository is
aggregated on its own by the code the other views use. Only counts cross
repositories, never a scar id. With one `--repo` every value equals what
`scar stats --json` reports inside that repository for the same window.

`per_scar` entries are those of §9.3 plus `repo`. They are sorted by descending
`count`, then ascending `id`, then `repo`. Scar 19 in one repository and scar 19
in another are two entries.

`per_repo` has one object per selected repository, in the order of `repos`:
`repo`, `total_firings`, `last_fired`, `most_fired`, `never_fired`,
`advisories`, and that repository's own value of every stage and health key.

Each top-level key is pooled in exactly one of these ways:

| Rule | Keys |
|---|---|
| Summed | `demotions`, `demotions_path_only`, `demotions_cooldown`, `demotions_reason_unknown`, `census_known`, `census_unknown`, `edits_multi_fire`, `edits_observed`, `command_firings`, `firings_kind_unknown`, `armed_firings`, `armed_unknown`, `violation_evidence_summarized`, `violation_evidence_unknown`, `firings_block_capable`, `firings_advisory`, `firings_block_unknown`, `firings_context_known`, `firings_context_unknown`, `verdicts_expected`, `verdicts_observed`, `verdicts_unresolved`, `verdicts_unplaceable` |
| Ratio of sums, `null` with no denominator | `cofires_per_edit` (summed census total over `census_known`), `path_only_ratio` (summed path-only matches over the summed census total) |
| Ratio of sums, or refused | `injection_rate`: `null` unless every repository with an observed edit is logging zero-hit passes. A repository that is not would add edits that all matched (#217) |
| Refused if any repository refused | `retrieval_misses`: `null` when it is `null` in any repository, so a refusal never counts as 0 |
| True if true in any repository | `instrument_disconnected`, `posttool_silent`. Recomputing them from sums would let a healthy repository hide a broken one |
| Recomputed | `all_firings_advisory`, from the summed capability counts. `last_fired_age_days`, from the newest firing in the set, so read `per_repo` to find a repository that has gone quiet |
| Per repository only, in `per_repo` | `most_fired` (a bare id names no scar across repositories). `never_fired` (ids read from that repository's scar files; `null`, never `[]`, when no store is found at that path). `advisories` (a share of one repository's firings, about an anchor in that repository; pooling would dilute it) |

`window.excluded_undated` and `rollup.unreadable` count rows that cannot be
placed anywhere in the log, as in the default view. They name no repository.

## 10. Signed promotion

Signing is optional and per repository. An `org` in `.scars/config.json` turns
it on. With it on, promoting a scar needs a person's touch on a signing key, and
the proof is stored in the scar file as an act. This section states the rules
that decide whether an act still belongs to a scar, and which commands may write
a scar that carries one.

The code is the source of truth. `tests/test_signing_contract.py` rebuilds the
constants, the worked example, the lint states, the verify states and the
command list from the code, and fails when this section disagrees. Scar's own
side is specified here: what it sends to the signer and the checker, and what it
relies on in their answers. What those programs do beyond that is not.

### 10.1 What is signed

The signed bytes are the output of `promoted_record` in `record.py`. Nothing
else rebuilds them. They are UTF-8 with LF line endings and one trailing LF,
in this order:

- `id: <n>`
- `type: <type>`
- `title: <title>`
- `severity: <severity>`
- `promoted_from: <path>`, only when the field is set
- `anchors:`
- one line `  - <kind>: <value>` per anchor, kinds in the order path, pattern,
  symbol, command, values in file order
- `---`
- the body, with CRLF and CR turned into LF and trailing whitespace removed

The record is built from parsed values, so quoting, key order and line endings
in the file cannot change the bytes. The parser has already removed leading and
trailing whitespace from the body.

Status, evidence, authors, `promoted_by`, confidence, expiry, review dates, the
act and the receipt are not in the record. So archiving, challenging, orphaning
and adding an evidence note never invalidate an act. Anchors are in the record
on purpose: moving one changes where the scar fires.

The block below is the record of a scar whose file quotes its title, lists its
anchors in the order command, symbol, pattern, path, uses CRLF line endings, and
carries status, evidence and an act. None of those show up in it.

```text
id: 7
type: fence
title: Retry loop is deliberate
severity: high
promoted_from: candidates/retry-loop.md
anchors:
  - path: src/net.py
  - path: src/util.py
  - pattern: retry\(
  - symbol: retry_with_backoff
  - command: git push --force
---
The backoff is slow on purpose.
Do not remove it.
```

Hash of the block above: `uEiC7uY8ZT_WOnAUSVgOFNb4GHGIRAZlZBdDrIHebxr0lag`

### 10.2 The hash

An act stores `inputs_hash`: the letter `u` followed by the unpadded base64url
of the bytes `0x12 0x20` and the SHA-256 of the record. `record_hash` computes
it. Scar computes it from the file every time and never stores it.

`act_inputs_hash` in `presence.py` reads `inputs_hash` out of an act without
looking at the signature. A match proves the act was made for these bytes. It
does not prove the act is genuine. Only the checker says that.

### 10.3 The subject

The subject ties an act to one scar in one repository: the scar id, a hyphen,
and the first 16 hex characters of the first-parent root commit
(`promotion_subject`).

Pattern: `^[0-9]+-[0-9a-f]{16}$`

An anchor rewrite does not change the subject. If git cannot name exactly one
root commit (not a repository, no commits, more than one root), there is no
subject, and every signing path refuses (`subject_for`, `machine_checks`).

### 10.4 The act's words

The consumer is `scar` and the action is `promote`. The action stays `promote`
for every signature, including re-signing and signing in place. The consumer
must never change: it is part of what is signed, and a new one would make every
stored act fail its recheck. The method is a fixed string in `presence.py`,
which the contract test pins. The validity window is one hour. It is a
constant, not configuration.

The signer and the checker are run only from the fixed absolute paths in
`presence.py`, never through `PATH`, with no variable or flag to move them.

| Name | Value | Meaning |
|---|---|---|
| `MAX_RECORD_BYTES` | `2048` | Largest record the signer will show |
| `MAX_RECORD_LINES` | `32` | Most block lines the signer will show |
| `WRAP_WIDTH` | `96` | Characters per block line before it wraps (private in `record.py`, measured by the test) |
| `CONSUMER` | `scar` | The consumer in every act |
| `ACTION` | `promote` | The action in every act |
| `METHOD` | fixed string in presence.py | The method in every act |
| `EXPIRES_IN_S` | `3600` | Seconds a fresh act stays acceptable, as a decimal string |
| `CHECKER_TIMEOUT_S` | `10` | Seconds Scar waits for the checker and for quick signer calls |
| `SIGNER_TIMEOUT_S` | `300` | Seconds Scar waits for a person at the signer's prompt |
| `CONFIG_NAME` | `config.json` | The config file inside `.scars/` |
| `SIGNER` | fixed absolute path in presence.py | The signer program |
| `CHECKER` | fixed absolute path in presence.py | The checker program |

An org that allows a shorter window than `EXPIRES_IN_S` answers
`validity_too_long` at the first-acceptance check, after the touch. The remedy
is a deliberate change to the constant.

### 10.5 Where the act lives

Two frontmatter lines: `promotion_act` (the compact signed act) and
`promotion_receipt` (the receipt id the checker returned).

Both are read at column 0 only. The parser and `with_act` share one definition
of the line, `ACT_LINE_RE` in `model.py` (`^promotion_(act|receipt):`). An
indented line that starts with one of the two names belongs to whatever block it
sits in: it is neither read as the act nor removed by `with_act`. No other key is
narrowed this way.

`with_act` in `signedpromote.py` sets them with a text edit of the frontmatter
and nothing else. Every existing column-0 line of either key is removed, and the pair
goes where the first one was. With none, it goes before `anchors:`, else at the
end of the frontmatter. The body is never read as frontmatter. The file's line
ending is kept.

A candidate never keeps an act or a receipt: `prepare_promotion` clears both.

### 10.6 Config

`.scars/config.json` is read only by `config.load`.

- `org`: a non-empty string. It turns signing on.
- `signed_from`: a whole number of 1 or more, the next free id when signing was
  turned on. It does not decide which scars need an act. It bounds the pins
  (every pin is below it), and lint offers the pin to add only below it.
- `pre_signing`: an object of scar id (a decimal string) to record hash
  (`record_hash`, as lint prints it). It pins the scars that were already
  active when signing was turned on. Absent means none.
- `candidate_review_after_matches`: a whole number of 0 or more (not `true`),
  default 10. It is how many shared-matcher matches (9.3, candidate activity)
  make a pending candidate worth a review. `0` turns the review-queue row and
  `over_threshold` off. It is applied at report time only and
  has nothing to do with signing. An older Scar ignores the key. An invalid
  value never fails the load, because the same load gates signing and
  `scar promote`: the threshold reads as `null` (not the default, a missing
  key is not a value), reports show `threshold: null` and
  `over_threshold: null`, and `scar lint` reports the key as an error.
- `near_miss` is an object with `scars`, a list of scar ids (whole numbers of 1
  or more, excluding `true`). Capture is opt-in. For example,
  `{"near_miss": {"scars": [19]}}` enables checks after reminders for scar 19
  only (9.15) when no experiments are enabled. The existing scar directory listing identifies whether the
  config file exists. With a session key, the hook reads a present config
  to find the key. Without observed scars, capture skips the firing log.
  Absent means capture is off for this key. Duplicate ids collapse. An empty
  list is valid and adds no ids. An older Scar ignores the key. An invalid value (not an
  object, `scars` missing or not a list, an entry that is not a whole number of
  1 or more) never fails the load, for the same reason as the key above: it
  reads as no value at all (capture is off, not an empty list) and
  `scar lint` reports the key as an error at `config.json`.
- `experiments.holdout` is an optional list. Each entry requires a unique `id`
  matching `[a-z0-9][a-z0-9._-]{0,63}`, a nonempty `scars` list of positive
  integers, numeric `share` strictly between 0 and 1, `assign` equal to `"v1"`,
  `prereg_sha256` of exactly 64 lowercase hex digits and boolean `enabled`.
  No default fraction is assumed. A scar may belong to at most one enabled
  entry. Invalid entries and all sides of a conflict stay off and produce
  `scar lint` errors. Valid unrelated entries still work. Enabled scars join
  the observation set in §9.15. Setting `enabled` to false restores normal
  reminders and leaves explicit `near_miss` opt-ins in place. See §9.17.

Under an org, every judged scar (10.13) carries an act, unless it has no act
and its id and current record hash are both pinned in `pre_signing`. Which
scars predate signing is a fact about history, so it is read from the config,
which only changes through review. It is never read from the scar's own id:
whoever writes a new file picks that number, so an unused id below
`signed_from` proves nothing. A scar with no id is an error under an org.

Signing is turned on by editing the config by hand: add `org`, set
`signed_from` to the next free id, and pin each active scar that has no act.
`scar lint` names the pin to add for each such scar below `signed_from`. A pin
at or after `signed_from` is refused: a scar promoted under the org carries an
act.

A file that exists and cannot be read, or has a bad `org`, `signed_from` or
`pre_signing`, is an error that stops the load (the preference key above is not). It is never read as "no org" or "no pins".
`signing_problem` refuses an org without `signed_from`, a `signed_from` past
the next free id, and a pin at or after `signed_from`. Promote and resign
refuse a config that lint would refuse.

### 10.7 No org, no signing

With no org, promote behaves as it always did and prints `not signed`.
`scar resign` refuses with "no org". No flag signs, and no flag skips signing.

### 10.8 The write gate

The only in-place write of a numbered scar is `write_active_scar` in `store.py`.
It protects a scar whose act matches its record, whatever its status. When the
old file's act matches, the new text is written in exactly two cases:

- the same act over the same record;
- a changed record with a different act whose `inputs_hash` is the hash of the
  new record.

Anything else raises `SignedRecordWouldChange` and leaves the file untouched:
a changed record with the old act kept, a dropped act, an altered act over an
unchanged record, text that no longer parses. An act that already mismatched or
cannot be read is not protected. The write goes through and lint reports it.

The gate does no cryptography. The second case proves the act was made for
these bytes, not that it is genuine.

So a tool that rewrites a signed scar has two outcomes: it signs the new
record, or it refuses. An act that matches its record is never left stale by a
tool.

A second rule holds for every numbered scar, signed or not: a write that
changes the record or the status keeps every evidence entry, in order, and
appends at least one. That entry is the dated note saying what the tool did
(`reanchored ... (tier: high)`, `fix-renames ... (git -M)`, `challenged ...`).
That entry names who did it (see "Who did it" below); a note with no actor
stamp does not count. A write that does not raises `UnrecordedRewrite` and
leaves the file untouched.
It is raised only for a code path that forgot its note, so it is a bug in Scar,
not a refusal. A file that does not parse, before or after, has no record to
compare and is not judged by this rule.

An amendment (5.1) is such a write. It changes the record, so it keeps every evidence entry, appends the `amended` note, and without an org is checked by `check_active_rewrite` before anything is written: a scar whose act matches but that has no org to renew it is refused up front, so a batch never half-writes. Under an org it signs the new record in place (10.12).

The limit: a tool signs only a scar whose act matches its record. A scar with a
stale act, or with no act (pinned or not), is written with no touch by
`scar reanchor --apply` and `scar orphan --fix-renames`, and lint reports it.

### 10.9 Sizes

The signer shows the whole record or refuses. A record over `MAX_RECORD_BYTES`
bytes or `MAX_RECORD_LINES` lines cannot be signed. Lines are counted as the
signer wraps them (`render_fit`): a printable ASCII byte is one character, any
other byte is four, an escape is never split, and a line wraps at `WRAP_WIDTH`.

Refusal happens before any touch (`render_check`, `preflight`,
`new_record_checks`). Lint warns about a candidate over either limit
(`render_fit_findings`). It never errors.

### 10.10 Order of a signature

1. Machine checks (`machine_checks`): both programs exist at their fixed paths,
   no scar file in the store is unreadable (see step 5), git can name the root
   commit, the checker has a head, and this machine's key is still enrolled.
2. Render check: the signer shows the record without signing it, or refuses.
3. The head is fetched again.
4. Sign. This is the touch.
5. First-acceptance check (`ingest`). The `seen` list holds the receipts of
   every scar file in the store, archived and orphaned ones included, sorted and
   unique. Signing refuses when any scar file cannot be read: it does not parse,
   is not valid UTF-8, or cannot be opened. The refusal names the files, says
   nothing was signed and points at `scar lint`. It is made in step 1, before the
   first prompt of a batch and before any touch, and made again before step 3 and
   after step 4 (after the touch it is a spent touch and nothing is written).
6. One write.

Promote runs steps 1 and 2 for the whole batch before the first touch, then
steps 3 to 6 for each scar in turn. Resign and the tools that sign in place run
steps 1 and 2 on the new text, and before step 6 they read the file again and
refuse if it changed since it was judged. Promote creates the active file with
an exclusive create. The others write through the gate.

An amendment under an org runs the same steps for one scar already on disk: steps 1 and 2 on the merged text before any prompt (`preflight` also refuses a challenged target there), the y/N of 5.1, then steps 3 to 6 through the in-place write, which reads the file again and refuses if it changed. The candidate is removed only after that write.

Nothing reaches disk unless the checker answered `valid: true` with reason `ok`
for these exact bytes, this subject and the consumer `scar`. A refusal after
the touch says the touch was spent and leaves the file as it was.

### 10.11 Which scars are signed

A scar is signed when it is active and its act matches its record (`is_signed`).
Only an active scar is ever signed (`check_signable_status`, `resign_target`).

| Status | Signed | Why |
|---|---|---|
| `candidate` | no | Promotion signs it as it becomes active |
| `amendment` | no | Promotion signs the target it amends, never the file |
| `active` | yes | |
| `challenged` | no | Refused: only an active scar is signed |
| `orphaned` | no | Refused: only an active scar is signed |
| `archived` | no | Refused, and archived is terminal |
| `template` | no | Not a scar |

A challenged or orphaned scar that lint reports for a stale or missing act is
signed in two steps: `scar reactivate N` returns it to `active` (status is not
in the record, so an act that matched still matches), then `scar resign --id N`
signs it. Reactivate prints the lint error it leaves, with that remedy. An
archived scar is never signed and lint does not judge its act (10.13): archived
is terminal, and the knowledge returns as a new candidate.

### 10.12 What each command does

| Command | Effect | Code | Pinned by |
|---|---|---|---|
| `scar promote` (org set) | One touch per candidate, written only after acceptance. A batch is a queue: a failure at k leaves 1 to k-1 promoted | `promote_one`, `_promote_one`, `preflight` | `tests/test_promote_signed.py` |
| `scar promote --yes` (an amendment) | The content fields, the `amended` note and, under an org, the act in one write of the same file, same id and name. Under an org only an active target is amended, after a y/N and with one touch; a cancelled touch, a refused sign or a file changed during the touch writes nothing and keeps the candidate | `_amend_one`, `_sign_in_place`, `prepare_amendment`, `commit_amendment` | `tests/test_amendment_signed.py` |
| `scar resign --id N` | Signs the record as it stands and swaps only the act and receipt lines. Refused when the act already matches | `resign_target`, `resign_one`, `_cmd_resign` | `tests/test_resign.py` |
| `scar reanchor --apply` | One touch. Anchors, notes and act in one write. Refuses otherwise | `_reanchor_apply`, `_sign_in_place` | `tests/test_sign_in_place.py` |
| `scar orphan --fix-renames` | Unsigned scars first with no touch, then signed scars in id order, one touch each. Each moved anchor gets a `fix-renames <date>: path <old> -> <new> (git -M)` note in the same write. A cancel stops the asking | `_orphan_fix_renames`, `_sign_in_place` | `tests/test_sign_in_place.py` |
| `scar orphan --apply`, `scar challenge`, `scar reactivate`, `scar archive`, evidence notes | Status and notes only. The record is unchanged, so the act still matches | `transition`, `append_evidence_note`, `write_active_scar` | `tests/test_write_gate.py` |
| hand edit of the record | The act goes stale and lint errors. `scar resign` is the remedy for an active scar | `downgrade_findings` | `tests/test_resign.py` |
| `scar lint` | Never signs. Reports the states of 10.13, and with `--verify-promotion` those of 10.14 | `downgrade_findings`, `verify_store` | `tests/test_signing_contract.py` |

### 10.13 Lint states

`downgrade_findings` is structural and needs no verifier, so CI runs it. Every
state is an error:

| Kind | When | Message contains |
|---|---|---|
| `act-without-org` | A scar has an act and the config names no org | `names no org` |
| `act-unreadable` | The act is not three segments, its payload is not base64url JSON, or it has no `inputs_hash` | `cannot be read` |
| `act-stale` | The act's `inputs_hash` is not the hash of the current record | `changed since it was signed` |
| `act-missing` | A scar that is not a candidate has no act and its id is not pinned in `pre_signing` | `carries no promotion_act` |
| `act-no-id` | A scar that is not a candidate has no id | `has no id` |
| `pin-stale` | A scar with no act is pinned, but its record hash is not the pinned one | `changed since signing was turned on` |
| `config-no-signed-from` | The config names an org without `signed_from` | `names an org but not signed_from` |
| `config-past-next-id` | `signed_from` is past the next free id | `is beyond the next id` |
| `config-pin-not-before-signed-from` | `pre_signing` pins an id at or after `signed_from` | `at or after signed_from` |

`act-unreadable`, `act-stale`, `act-missing`, `act-no-id` and `pin-stale` are
judged only for a status whose act lint judges in the lifecycle table
(`act_judged`): active, challenged and orphaned. An archived scar is
not judged: it never fires, is terminal and no command can sign it, so an error on
it could never be cleared. The message ends with the command that clears it
(`_resign_hint`): `scar resign --id N` for an active scar, and for a challenged
or orphaned one `scar reactivate N`, then `scar resign --id N`. A scar with no
id has no number to resign, so `act-no-id` says to make the file a candidate
and run `scar promote`.

Amendments are judged separately and never by this table (they carry no act; `amendment` is not act-judged). Only a pending one (status `amendment`) is judged: an archived amendment is history, lint skips it, and it is absent from the `amendments` list and the review queue. `scar lint` reports as errors: a missing, unreadable or repeated `amends`, `amends` or `amends_base` on a `status: candidate` file (the message names `status: amendment`), `amends_base` without `amends` or a malformed one, no scar with that id, an id carried by several scars, a target that is not active or challenged (under an org, not active), a changed `type`, a `note:` entry, and an amendment that changes nothing (its amendable fields equal the target's and it adds no evidence). It reports as a warning an `amends_base` that no longer matches the target (`scar changed since the draft`, remedy: delete the candidate and run `scar amend` again). `scar promote` refuses on any of them and writes nothing.

### 10.14 Verify states

`scar lint --verify-promotion` checks the act of each scar that still injects
(active or challenged) and prints one state per scar. States are reported and
never lint errors. Only `rechecked: true` from the checker is `verified`.

| State | Meaning |
|---|---|
| `verified` | The checker answered `rechecked: true` |
| `unverified` | The scar has no act |
| `not proven: <reason>` | The checker answered anything else. Its reason is shown as it came |
| `not verified: verifier not installed` | Nothing at the checker's fixed path |
| `not verified: no org in .scars/config.json` | File missing, invalid, or `org` absent or empty |
| `not verified: repository root commit unavailable` | git cannot name the root commit |
| `not verified: verifier failed` | Nonzero exit, timeout, or output that is not the expected JSON |

### 10.15 What this section does not claim

- `seen` holds the receipts of every scar file that can be read, and signing
  refuses while any scar file cannot be read. A scar file in `.scars/candidates/`
  is not part of the list: no act of a candidate exists.
- Nothing proves that a title or body can never make `promoted_record` differ
  between parse and reserialize. `new_record_checks` guards the in-place case by
  comparing hashes with placeholder act and receipt lines, and refuses before
  any touch when they differ. That is a guard, not a guarantee.
- The signer's and the checker's own protocol is out of scope: what the touch
  shows, and what the recheck accepts.

### 10.16 Tests that pin this section

`tests/test_signing_contract.py` ties this section to the code. The gate rule is
pinned by `tests/test_write_gate.py` and the size boundaries by
`tests/test_render_fit.py`. The contract test only checks that the constants and
the outcomes stated here match them.

### 10.17 The amendment base

`amends_base` is `amendable_hash` of the target at the time the draft was made: `u` plus unpadded base64url of a SHA-256 multihash (`0x12 0x20` then 32 bytes), the same shape as the record hash of 10.2. It is computed over the parsed amendable fields of 5.1, as the bytes `scar-amendable-v1\n` followed by compact, key-sorted JSON of those fields (the body with line endings normalized and trailing whitespace removed). Quoting, key order and CRLF in the file cannot change it, and `confidence: 0.80` and `0.8` are equal. A missing `review_after_firings` and `0` are different values. Evidence, status, notes, act and receipt are outside it, so a challenge note added after the draft does not make the draft stale. Adding a field to the amendable list changes every hash, and every pending amendment then reads stale: loud on purpose.

Its job is to stop an amendment written against an old version of a scar from silently replacing a newer one. It guards against accident, not forgery. It is not authentication: anyone who can write a candidate can copy the current hash into it, and nothing here claims otherwise. What stands between an amendment and an active scar is the human who runs `scar promote` and reads the diff, and under an org the touch of 10.12. The diff shown is the file's own bytes against the bytes that will be written, so a key or comment the rewrite drops and a line it moves are visible, and every character that can hide or fake content (controls, format characters such as a bidirectional override or a zero-width space, line and paragraph separators, exotic spaces) is shown as the `\xhh` of its bytes, so an escape sequence in a candidate cannot hide a line. Printable text in any script is shown as it is.

### 10.18 Tests that pin amendments

`tests/test_amendment_status.py` (the status, the refusals, every listing surface), `tests/test_record.py` (classification, hash vector, merge, escaping), `tests/test_amendment.py` and `tests/test_amendment_signed.py` (flow, refusals, signing), `tests/test_lint.py` (the verdict table) and `tests/test_docs.py` (this text).
