# Scar Format Specification: v0.1

The scar file format, specified independently of any tool. The format is the
long-term bet: tools (this repo's CLI and hooks included) are replaceable
consumers. Stability promise: v0.x may add optional fields; it will not
remove or re-type the fields below.

## 1. Location and naming

```
<repo-root>/.scars/
├── README.md                      # human contract, not a scar
├── template.md                    # copy-me, not a scar (status: template)
├── NNNN-<slug>.<type>.md          # active/archived scars, NNNN zero-padded
└── candidates/
    └── <slug>.md                  # proposed scars awaiting human review
```

Self-reported false triggers (free text, one dated line each) are not repo
content. The reference tool keeps them per machine in its state directory,
`<state dir>/fp-log-<sha1 of the resolved repo path>.txt`; `scar gc` prints
the exact path.

Files named `README.md`/`template.md` (case-insensitive) or prefixed `_` are
never parsed as scars. The directory is `.scars`, plural, exactly.

## 2. File format

UTF-8 Markdown with a mandatory YAML frontmatter block (`---` fenced, first
bytes of the file). **A file without frontmatter is not a degraded scar; it
is not a scar at all**, and conforming tools MUST surface it as broken rather
than skip it silently.

The frontmatter is a constrained YAML subset, parseable line-wise (no nested
maps beyond the forms below, no multi-line scalars, no anchors/aliases). This
is deliberate: consumers in hook hot-paths parse with zero dependencies.

### Fields

| Field | Required | Type / values | Notes |
|-------|----------|---------------|-------|
| `type` | yes | `deadend` \| `fence` \| `landmine` | semantics §3 |
| `title` | yes | one line | searchable, states the constraint |
| `id` | active scars | integer, unique per repo | assigned at promotion |
| `severity` | yes | `low` \| `medium` \| `high` \| `critical` | ranking input |
| `confidence` | yes | float 0..1 | static authored ranking weight; dynamic decay deferred (SPEC §5, issue #95) |
| `created` | yes | ISO date | |
| `authors` | yes | inline list | the runtime that drafted it, e.g. `"claude-code"`, `"codex"`, `"cursor"`. Never the human reviewer (that is `promoted_by`) and never a role word such as `agent` or `maintainer`. The template carries the placeholder `"<your-runtime>"`; `scar lint` refuses a candidate that still holds it or a role word. `scar_draft` fills it from the connected MCP client |
| `promoted_by` | active scars | string | the human who promoted it. Written only by `scar promote`, which overwrites anything a candidate carried. Empty on scars promoted before the field existed, and never inferred from `authors` |
| `promoted_by_source` | optional | `explicit` \| `git-config-interactive` \| `git-config` | how strongly `promoted_by` is evidenced. `explicit` = a name was typed with `--reviewer`. `git-config-interactive` = no name typed, but `promote` ran at a terminal, so a person was there. `git-config` = no name typed and no terminal recorded, which is the unattended shape `lint` warns on. Written only alongside `promoted_by`, never on its own. Absent on scars promoted before the field existed, and plain `git-config` on scars promoted before interactivity was recorded, so neither absence proves an agent did it |
| `promoted_from` | active scars | path relative to `.scars/` | the candidate file this scar was promoted from, e.g. `candidates/tried-x.md`. Written only by `scar promote`, which overwrites anything a candidate carried, so a reader links scar to candidate without re-deriving the active filename. Part of the promotion record when present. Absent on scars promoted before the field existed, which are not rewritten |
| `anchors` | yes, ≥1 | list of `- path:`, `- pattern:`, `- symbol:`, and/or `- command:` | §4 |
| `evidence` | recommended | list of `- commit:`/`- pr:`/`- issue:`/`- incident:`/`- note:`/`- url:` | absent ⇒ challengeable on sight; `issue:`/`url:` are durable forms that survive squash-merge |
| `expires.condition` | recommended | quoted string | what change obsoletes this scar |
| `expires.review_after` | recommended | ISO date | forces periodic freshness contact |
| `expires.review_after_firings` | optional | non-negative integer | forces a review once the scar has fired this many times since its last revision; absent ⇒ per-type default (`landmine` 10, `fence` 15, `deadend` disabled), `0` ⇒ never escalate |
| `status` | yes | `candidate` \| `amendment` \| `active` \| `challenged` \| `archived` \| `orphaned` \| `template` | lifecycle §5. `amendment` lives in `candidates/` only and is written by `scar amend`, never by hand |
| `amends` | amendments | positive integer, unquoted, one line | id of the active or challenged scar the amendment would change. An amendment without a readable one is a lint error; active scars never carry it |
| `amends_base` | amendments | `u` + 46 base64url characters | fingerprint of that scar's amendable fields when the draft was made; a mismatch later is a lint warning. Needs `amends`; active scars never carry it |
| `receipt_id` | reserved | string ref | **reserved, not yet parsed.** Optional pointer to a cryptographic provenance receipt; see note below. |

`receipt_id` is a forward-compatibility reservation, not a live field. Scar's
trust model is social by design (git history, `authors`, evidence-by-reference);
that is sufficient within one repo or org. It does **not** carry across orgs that
share no git history: the future cross-org / org-graph layer where "this dead end
hit N teams" must be attributable. `receipt_id` reserves the slot for a signed,
content-addressed receipt (e.g. [vitni](https://github.com/Daily-Nerd/vitni))
bound to an authorship (`scar_draft`) or promotion event. No tool emits, requires,
or validates it today, and the line-wise parser ignores it like any unknown key,
so existing scars are unaffected. It will not become required in v0.x.

### Reading values

A key that is not in the file is absent and takes its default. A key that is in
the file but has no readable value is **present but unreadable**: an empty
value, `""` or `''`, a comment-only value, a malformed number, or a list item
with nothing after its key. It is never read as a default and
never read as the line below it. A value on a later line counts only when that line is
indented deeper than the key (list items are measured at the dash, tabs count
as 8) and only its first line is read. A next line at the same or a lower
indent is its own key. A list dash on its own line with its key on a deeper line
below is one entry, the same as `- path: src/a.py`. A list or evidence value that
starts with `#` is data (`- issue: #42`); `key: # note` is empty only for a
scalar field, and a deeper line below it does not rescue it. Shapes with two readings
(a dash alone before a key that is not deeper, or before a deeper scalar key, or a
`- key:` whose value would be the next item) are unreadable, never guessed.

`scar lint` reports each unreadable field as an error. A scar whose `id`,
`type`, `title`, `severity`, `promoted_from`, anchors or `status` is unreadable
does not fire and is listed as broken; an unreadable `confidence` or evidence
item is an error but the scar still fires. Conforming tools MUST refuse to write
or sign a scar with an unreadable field rather than write it back as a default,
and MUST write a value so that the reader reads it back as the same value.
SPEC §1 has the full rule.

Body: prose after the frontmatter, 5–15 lines. What happened, why, what a
future editor must do instead, written for a reader with zero context.
Qualification test before writing at all: *"Would this mistake plausibly
recur in a different context?"* (arXiv:2607.13091). A one-off does not
qualify, however painful it was.

## 3. Type semantics

- **`deadend`**: an approach was tried and failed. Protects against
  *re-attempt*; primary anchor is usually a `pattern` (the approach
  reappearing in new code anywhere).
- **`fence`**: code looks wrong but is intentional. Protects *existing code
  from change*; primary anchors are paths.
- **`landmine`**: changing A breaks B non-obviously. Anchors the trigger
  site; body names the blast radius.

## 4. Anchors

- `path:`: repo-relative file or directory prefix. Matches any file whose
  repo-relative path starts with it.
- `pattern:`: case-insensitive regex, quoted. Tested against (a) the
  repo-relative path of an edited file and (b) the *new content* being
  written. A content hit is the strongest signal a consumer can receive.
- `symbol:`: function/class/method name resolved via tree-sitter; survives
  file moves. Resolution requires the optional extra
  (`scar-cli[symbols]`); without it the anchor silently does not resolve
  and `scar lint` warns.
- `command:`: case-insensitive regex, quoted, tested against a **shell
  command about to execute** (issue #175), never against paths or file
  content, so it cannot self-match. Raw-regex contract like `violation:`:
  quotes stripped, nothing un-escaped. A hit is act-proof (full-body tier).
  Exempt from content liveness (a command regex has no file to rot
  against); `expires.review_after` is its freshness mechanism. `scar lint`
  errors when the regex is invalid, matches the empty string, or is
  ReDoS-prone.

Conforming consumers rank by `anchor_strength × severity × confidence` and
cap injection at **3 scars / ~700 chars body each**: the fatigue budget is a
format-level guarantee, not a tuning knob.

## 5. Lifecycle

```
candidate ──promote (human)──▶ active ──challenge──▶ challenged ─▶ upheld (confidence↑)
    │                            │                        └──────▶ archived
 discard                    anchors rot
                                 ▼
                             orphaned ──re-anchor──▶ active
```

- New scars are ALWAYS born in `candidates/` (humans or agents author; only
  humans promote). Promotion assigns the next free `id`, renames to
  `NNNN-<slug>.<type>.md`, sets `status: active`, appends the reviewer.
- Nothing is ever silently deleted: archived scars keep their file with
  `status: archived`; orphaned anchors are surfaced loudly, never dropped.

## 6. Conformance

A conforming consumer: parses every `.md` under `.scars/` except the skip
set; treats unparseable files as broken and reports them; fires only
`status: active` scars; honors the injection cap; never blocks an edit
(advisory by default; blocking is an explicit, opt-in, per-severity choice
in CI only).

Reference implementation: `src/scar/` in this repository (`scar` CLI:
init/lint/status/promote/check/why/inject/harvest).
