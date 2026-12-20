---
sidebar_position: 5
title: Agent integration
description: Native Claude Code and Codex plugin hooks, Windsurf/Cascade hooks, MCP, and the git-native fallback.
---

# Agent integration

Scar treats AI agents as first-class users: they trigger scars, they read scars, and they author scars (into `candidates/`, behind the human promotion gate).

## Where `scar skill install` writes

`scar skill install` puts the scar-authoring skill at a native path per host. Every
path below comes from that host's own documentation for where it looks for skills,
except Claude Code, which Scar has actually watched load the file. Nobody has yet
confirmed the other four hosts read the file Scar writes there. Run
`scar skill status` to see the resolved path and installed/not-installed state for
every host on this machine.

| Host | Destination | Confirmed loading it? |
|---|---|---|
| Claude Code | `~/.claude/skills/scar-authoring/` | Yes, observed in daily use |
| Codex | `$CODEX_HOME/skills/scar-authoring/`, and `~/.codex/skills/scar-authoring/` when that variable is unset | No. File is written and present on disk; nobody has watched Codex load it |
| Cursor | `~/.cursor/skills/scar-authoring/` | No. Path is per vendor documentation only |
| opencode | `~/.config/opencode/skills/scar-authoring/` | No. Path is per vendor documentation only |
| Windsurf | `~/.codeium/windsurf/skills/scar-authoring/` | No. Path is per vendor documentation only |

Windsurf was renamed Devin Desktop in mid-2026, but its on-disk paths still use the
old `windsurf`/`codeium` names, which is why the host key here is still `windsurf`.

`scar skill install --all` writes to every detected host the plugin does not
already serve, including hosts an earlier `scar skill install` already wrote to:
re-running install is the documented step after an upgrade, because the installed
skill is a static copy. `scar
skill install --runtime <host>` targets one. Install refuses to write to a host it
did not detect on the machine, rather than create a skill directory nothing reads.

With no `--runtime` and no terminal to ask on, `scar hook install` and
`scar skill install` refuse to choose among several hosts: they write nothing,
print the commands to run, and exit `2`. Finding nothing to install exits `0`.

## Where Scar keeps its state

Machine state (the firing log, the candidate activity log, hook failure log,
drafter markers, Cascade block-once state) is named `~/.scar/state/`, not a folder inside any agent's
config. Set `SCAR_STATE_DIR` to use another folder; it wins over everything
else and Scar makes no filesystem call to resolve it. An empty `SCAR_STATE_DIR` is treated as unset.

`candidate-activity.jsonl` in that folder records when a pending candidate
matched an edit or command, so a reviewer can tell which drafts are worth
promoting. It is never shown to an agent: hook output is byte-identical with
or without pending candidates, and a failure while recording is only a row in
the hook failure log. `scar status --json` and `scar lint --json`
report the count as `matched` per candidate. It counts matches by the same
matcher active scars use, on every runtime, so it is not a firing count
(Windsurf shows the agent a reminder only when it blocks). The counts are local to
the machine and empty in CI. When Scar writes no state on a machine the entry
says `not_measured: "no_state"` instead of a zero. `candidate_review_after_matches`
in `.scars/config.json` (default 10, `0` turns it off) sets when a candidate
shows up in `scar lint --review-queue`.

When `~/.claude` exists, `~/.scar/state` is a symlink. The bytes still live in
`~/.claude/scar-state`, where older versions keep writing, so an older Scar and
a newer one share the same files. They will move once, in a later release that
drops support for older CLIs. Until then, be careful deleting it by hand:
`rm -rf ~/.scar/state/` with a trailing slash follows the link and deletes the
whole history folder behind it. To remove only the link, run
`rm ~/.scar/state` with no trailing slash.

When ~/.claude does not exist (a machine with no Claude Code), `~/.scar/state`
is a real folder from the first run, marked as Scar's own so later runs keep
using it. Scar never creates ~/.claude or anything inside it, in any state described here. If an older
Scar later creates `~/.claude/scar-state` and writes there, the newer one keeps
using `~/.scar/state`, never merges or moves the two, and `scar agent doctor`
reports how many entries an older CLI has put in the other folder. Doctor also reports a link
whose target is a file or not writable as `unusable`, with the steps to fix it.

When Scar cannot use `~/.scar/state` and ~/.claude exists, it writes to
`~/.claude/scar-state` directly and touches nothing else. That happens when
`~/.scar` is a file or cannot be created, when symlinks are unsupported (on
Windows, turn on Developer Mode), when `~/.scar/state` already exists as a real
folder or file, and when it is a link to somewhere else (Scar never writes
through that).

When ~/.claude does not exist and `~/.scar/state` cannot be used for one of
those reasons, no state is written at all, because writing the legacy folder
would create ~/.claude and make Scar look like an installed Claude Code. Hooks
stay silent and exit 0 (a Cascade block-once degrades to showing the scar as a
note). A command you run yourself says why on
every human command, since there is nowhere to record that it was said. Scar
never creates ~/.claude in that case either.

In every case a command you run yourself prints the reason once on stderr
(every time when no state can be written), hooks never print, and
`scar agent doctor` always shows a `state:` line naming the blocking path and
the steps to fix it.

## Optional reminder study

Automatic reminders are on as usual. To compare sessions with and without a
particular reminder, add `experiments.holdout` to `.scars/config.json`.
Keep any existing signing and repository settings. This example is disabled.

```json
{
  "experiments": {
    "holdout": [
      {
        "id": "retry-v1",
        "scars": [1],
        "share": 0.25,
        "assign": "v1",
        "prereg_sha256": "8c0b9fe59e881e3865eba40d35fed58c87816d629c3079cc70b0570280a2a04e",
        "enabled": false
      }
    ]
  }
}
```

1. Write the study plan before collecting data. Use `shasum -a 256 plan.md`
   and replace the example fingerprint with the first 64 characters of the
   output. The plan itself stays local.
2. Choose the scar ids and the fraction of sessions to withhold. Here
   `share` is 0.25, so roughly one in four sessions would skip scar 1.
   Keep the settings fixed under one id. Pick a fresh id for a changed plan.
3. Review the risk below before setting `enabled` to `true`. Run `scar lint`.
   Invalid entries and overlapping enabled studies leave affected reminders
   on. To stop, set `enabled` back to `false`.

**In Windsurf a withheld block lets the action proceed.** A post-action
warning cannot prevent it. Only study rules for which skipping that block
is acceptable. Without a session id, Scar keeps the reminder. Claude Code,
Codex and Windsurf keep their normal warnings after an action. Manual
queries through `scar why`, `scar inject` and MCP still work in every group.

The precheck's `holdout` map records the group separately from shown ids.
For enabled scars the Claude Code and Codex Bash hooks also record later
checks in `near-miss.jsonl`, including a `firing_arm` when known. This
summary contains no search text. A command that matches a rule can still
appear as a target in the local firing log and Windsurf retry state.
Use `scar stats --json --prereg-file plan.md` to
[read the counts and check the plan](methodology.md#reading-a-reminder-study).

## Claude Code (reference integration)

**Recommended: install the plugin** from the marketplace: hooks and the scar-authoring skill arrive together.

Manual fallback:

```bash
scar hook install                # detects installed hosts, asks which to wire (--all, --runtime X)
scar skill install               # same detection for the scar-authoring skill
scar hook status                 # every host with the channel that serves it (settings, plugin, none)
```

With no `--runtime`, install detects the hosts on this machine: on a terminal it asks per host, refreshing one already wired through its settings file and skipping one served by the plugin unless `--force`; without a terminal it installs or refreshes only when exactly one such host is detected, otherwise it prints the host table and the exact commands and writes nothing.

How the hook behaves:

- `PreToolUse` on `Edit|Write|MultiEdit|NotebookEdit`: resolves the target path, runs `scar inject --path <target> --top-k 3`, and emits ranked scars as `additionalContext`. Advisory, never blocks the tool call.
- `PreToolUse` on `Bash`: fires command-anchored scars against the shell command about to execute (`scar inject --command "<cmd>"` is the same surface for other runtimes): the injection path for run-a-command mistakes that edit anchors cannot cover.
- `PostToolUse`: runs any armed `violation:` regex against the edit just made and logs fired→violated events.
- Everything is installed only by explicit command; `scar hook uninstall` removes it cleanly.

After upgrading scar-cli, re-run `scar skill install`. The installed skill is a static copy and does not update itself.

## Codex (native hooks)

```bash
scar hook install --runtime codex
```

Writes `~/.codex/hooks.json` (honours `$CODEX_HOME`), Codex's user-level hooks
file and the direct analogue of Claude Code's `settings.json`. Other tools
register there too, so Scar **merges** into it and never rewrites it wholesale;
a file that no longer parses is refused rather than clobbered.

Then open `/hooks` in Codex, review the three Scar entries, and trust them.
**This step is not optional.** Codex skips an untrusted hook *silently*: no
error, no stderr, so an untrusted install is indistinguishable from a working
one until you notice nothing ever fires. An upgrade that changes a hook
definition requires review again.

Once trusted:

- `PreToolUse` on `Bash`: fires command-anchored scars before the command runs.
- `PreToolUse` on `apply_patch`: parses every touched path and added line, ranks
  across the whole patch, deduplicates matches, and emits at most three scars
  as advisory `additionalContext`.
- `PostToolUse` on successful `apply_patch`: reports armed `violation:` matches.

Codex exposes edits as one `apply_patch` program, not as Claude Code's
structured tool calls, which is why the matchers are `Bash|apply_patch` rather
than `Edit|Write|MultiEdit`.

The adapter never denies or rewrites a tool call. Malformed payloads, missing
binaries, and internal errors fail open. A session-start notice is the single
visible warning when the hooks are wired but `scar-cli` cannot be resolved.

```bash
scar hook status --runtime codex
```

reports what is in the file. It cannot see Codex's trust record, so an entry
shown as `installed` may still be untrusted: trust state belongs to the host,
and Scar does not pretend it can infer it. `scar agent doctor` verifies the
binary path the hooks route through.

The Scar plugin ships the authoring skill only on the Codex side. `scar hook install --runtime codex` is the supported way to get push delivery.

MCP and direct `scar inject` remain useful pull companions and the fallback for
users who install only `scar-cli`.

## Windsurf / Cascade (block-once injection)

Cascade runs shell commands on lifecycle events, configured per workspace in a committable `.windsurf/hooks.json`:

```bash
scar hook install --runtime windsurf     # run inside the repo
scar hook status --runtime windsurf
```

Windsurf counts as installed when `~/.codeium/windsurf` exists or a `windsurf` binary is on `PATH`, the same test `scar skill install` uses. Because its hook config is a repo file, plain `scar hook install` only offers it inside a git repo (outside one it is listed as `needs a git repo`), and `--runtime windsurf` refuses to write outside a git repo.

This wires `pre_write_code` and `pre_run_command` (injection) plus `post_write_code` (the `violation:` tripwire) to `scar cascade-hook`. An existing `hooks.json` is **merged**, never overwritten, so your team's own hooks keep their place and run first.

**Why blocking.** Cascade has no `additionalContext` equivalent: on exit 0 stdout reaches the Cascade UI only, never the model. The one channel into the agent's context is a blocking exit, which surfaces stderr and cancels the pending action. So a firing scar bounces the action **once**:

1. The agent is about to write code (or run a command) that an armed scar anchors. The action is cancelled and the scar arrives on stderr, compact: label line plus the one rule that matters.
2. The agent retries the identical action. This time it goes straight through, informed.

The block applies once per conversation, scar and target while the entry
remains in the retry file. Entries expire after 24 hours and the file keeps
the 1,000 newest keys. A withheld block uses a separate key so a study
cannot consume the next real block. If the file cannot be saved, Scar lets
the action proceed and skips recording the block.

**Precision bar is deliberately higher here** than in Claude Code. A false firing there spends tokens; here it cancels something the user can see. So only content-signal matches block: the pattern hit the pending edit, the symbol resolved, or the command *is* the recorded mistake. Path-proximity matches print a one-liner to the UI for the human and never block anything.

Firings and violations land in the same log `scar stats` reads, tagged with the runtime that produced them.

**Known no-op:** Cascade does not load hooks while a workspace is open in Restricted Mode. Install still succeeds; the hooks simply never run there.

For pull access as well, Windsurf speaks MCP, see below.

## MCP server (any MCP-capable agent)

```bash
scar mcp
```

A dependency-free stdio server speaking newline-delimited JSON per the MCP spec. It exposes:

| Tool | What it does |
|---|---|
| `scar_query` | Ranked scars for paths, content, or a unified diff |
| `scar_why` | Full scar history anchored to a path |
| `scar_draft` | Write a candidate scar, only ever to `.scars/candidates/` |

Config snippets for supported hosts:

```bash
scar agent doctor
scar agent config codex      # or: cursor, windsurf, opencode
```

## Every other runtime: git-native

No hook API? `scar draft-check` runs from a plain git hook and nudges *any* agent (or human) toward authoring, driven entirely by git evidence: revert language in commit messages, actual `git revert`/`reset --hard` history, churn:

```bash
scar hook install --git      # writes .git/hooks/post-commit
```

Throttled to one nudge per hour per repo, advisory only, always exits 0. And `scar agent skill` prints the full authoring contract as text for pasting into any runtime's instructions.

## Orchestrators and sub-agents

Sub-agents launch in fresh contexts: edit-anchored scars reach them (the hook fires inside their session), but process-level knowledge (command traps, workflow rules) only arrives if the launch prompt carries it. `scar brief --compact` makes that mechanical:

```bash
scar brief --compact --paths src/payments/ --max-chars 1500
```

One tight line per scar, severity-ordered, byte-capped, plain text with omissions reported (never silent). Command-anchored scars are always included: they are precisely the ones the edit hook cannot deliver. Orchestrator pattern: run it with the files the sub-agent will touch, prepend the block to the launch prompt.

## Unreadable values

A frontmatter key that is in the file but has no readable value is present but unreadable: an empty value, `""`, `''`, a comment-only value, a malformed number, or a list item with nothing after its key. `scar lint` reports each one as an error, so a consumer CI that gates on lint turns red on upgrade until the value is fixed by hand. A scar with an unreadable `id`, `type`, `title`, `severity`, `promoted_from`, anchor or `status` does not fire; it is listed as broken in `scar status`, in the session warning and in `scar_query`. An unreadable `confidence` or evidence item is an error and the scar still fires. Commands that rewrite a scar (`challenge`, `archive`, `reactivate`, `promote`, amendment merge, signing) refuse and change nothing until the field is fixed, and `scar amend` refuses to draft over a scar with an unreadable field. A list or evidence value that starts with `#` is data (`- issue: #42`), and a dash on its own line with its key on a deeper line below is one list entry. A shape with two readings (a dash on its own line before a key that is not deeper, or before a deeper scalar key such as `status`, or a `- path:` whose value would be the next `- path:` item) is unreadable as well, and `key: # note` over a deeper line is unreadable too: the reader never guesses which line counts. A rewrite writes a value so that it reads back as itself, quoting one that starts with `#` or has an outer space.

## Trust model

An active file in `.scars/` is code that becomes agent instructions: it is injected into every matching edit as if a person had vetted it. So the question to ask of a repository is who can make a scar active, and the answer is whoever can merge to the branch agents read.

Outside contributors can draft candidates in `.scars/candidates/`. They cannot promote, and a maintainer does. The merge is the approval: a pull request that adds or edits an active scar deserves the same read as one that changes code.

A repository with several maintainers should add `.scars/ @your-org/your-team` to `CODEOWNERS` and require code-owner review on the protected branch. On a single-maintainer repository that setting blocks the owner's own pull requests, because GitHub does not let you approve your own PR. There the maintainer's merge is the approval, and this repository does the same: it lists the owner for `.scars/` in `CODEOWNERS` without requiring review.

Amending an active scar follows the same gate. `scar amend <id>` writes a candidate that carries the scar's current fields plus `status: amendment`, `amends` and `amends_base`, and `scar promote` applies it only after printing the diff and asking y/N (`--yes` skips the question, never the diff). Only the content fields change; id, type, status, authors and the existing evidence are kept, new evidence the draft adds is appended (notes are never taken from a draft), and one `amended` note names who promoted it. Without an org, an amendment that would change the record of a scar whose act still matches it is refused by the write gate of the spec (section 10.8): `scar N is signed: this rewrite would change its record`. Under an org the target must be active, and the same write signs the new record after one touch, so the act is renewed. `amends_base` is a fingerprint of the scar as it was when the draft began, so a draft made against an old version is refused rather than overwriting a newer one. It guards against accident, not forgery: it is not authentication, since whoever writes the candidate can copy the current value. The review is the diff and the person who reads it. An agent cannot draft an amendment through `scar_draft`, which refuses `amends`. A CLI older than the release that added amendments refuses the file (`status is amendment, only candidate can be promoted`) instead of promoting it as a duplicate scar, and its `scar lint` reports `invalid status 'amendment'`: update that CLI to use amendments. Pinning `scar-version` in `scar.yml` only covers CI, which is why the status carries the control.

Provenance fields (`promoted_by`, `promoted_by_source`, `promoted_from`) are a record and prove nothing on their own. They are plain frontmatter, anyone who can put a file in `.scars/` can type any name into them, and no lint check can tell a true value from a forged one. Signed promotion is the proof where it is configured (see [Signing promotions](#signing-promotions)). Without it, trust rests on who can merge, whatever the file claims about itself.

## CI

```bash
scar check src/ --exit-code                   # gate on firing scars
scar check --diff changes.patch --exit-code   # gate on violation: tripwires against a diff
scar check --diff changes.patch --fail-violations   # exit 1 only when a violation: pattern trips, not on a path match
scar sweep --exit-code                        # same tripwires over the whole tree, read-only; hits fail the build
scar lint                                     # format, dead tripwires, overdue reviews, rot
```

Advisory by default everywhere; CI opts into strictness explicitly.

### Reusable workflow

On GitHub Actions, call Scar's reusable workflow instead of copying a recipe. Copies drift: each one picks its own pin and its own set of checks, and the old pins hide defects newer releases report.

```yaml
# .github/workflows/scar.yml in your repository
name: Scar
on:
  pull_request:
  push:
    branches: [main]

jobs:
  scar:
    uses: Daily-Nerd/Scar/.github/workflows/scar.yml@vX.Y.Z
    with:
      scar-version: X.Y.Z
      sweep: true
```

Replace `vX.Y.Z` with a release tag and `X.Y.Z` with the same release. Repos that pin actions by commit can use the tag's full commit SHA instead (`scar.yml@<40-char SHA>  # vX.Y.Z`). Give one of `scar-version` or `from-checkout`. `scar-version` has no default, because the release token cannot write workflow files. The ref and `scar-version` together are the pin, so the gate changes only when you change those two lines. Bump both to upgrade, and read the changelog first, since a newer release can turn a scar that used to pass into a lint error.

The workflow checks out your repository with `fetch-depth: 0` (evidence reachability needs history) and installs scar with every dependency from a `uv.lock`, verified against its hashes. With `scar-version` it clones Scar at the tag `vX.Y.Z` and uses that release's lock, so a dependency that changes on PyPI after the release cannot enter your CI, and a hash mismatch fails the job. With `from-checkout` it uses the lock of your checkout. uv is pinned to an exact version and its download is checksum-verified, and every action is pinned by commit SHA. Every input reaches the shell as an environment variable. This needs a `scar-version` from the release that introduced `.github/scripts/install-scar.sh`; an older one fails with a clear error.

| Input | Type | Default | What it does |
|---|---|---|---|
| `scar-version` | string | none, one of `scar-version` or `from-checkout` | `scar-cli` release to install, from the lock at that release's tag. Use the release the `@vX.Y.Z` ref points at. Consumers pin this. |
| `from-checkout` | boolean | `false`, one of `scar-version` or `from-checkout` | Install scar from the checked-out repository instead of PyPI. For running a checkout of Scar itself or a fork. Giving both inputs, or neither, fails the job before anything installs. |
| `symbols` | boolean | `true` | Install scar with the `[symbols]` extra so symbol anchors are checked. With `false` the extra is not installed and lint passes `--allow-unchecked-symbols`, counting symbol anchors as live. The flag and the refusal it releases exist only in `scar-cli` releases newer than 0.37.3; on an older pin the flag is not passed and the input has no other effect. |
| `fail-orphans` | boolean | `true` | `scar lint --fail-orphans`: fail when every anchor of a scar resolves to nothing. Also fails, without the extra, when the orphan verdict of a scar rests on symbol anchors that could not be checked (every other anchor dead or absent). A scar with a live path anchor never does. |
| `fail-partial-rot` | boolean | `false` | `scar lint --fail-partial-rot`: fail when a scar has a dead anchor among live ones. Also fails, without the extra, when a scar has a symbol anchor that could not be checked beside another anchor that could be live (a live path, pattern or command anchor, or a second symbol anchor). |
| `sweep` | boolean | `false` | Also run `scar sweep --exit-code`: every armed `violation:` pattern over the whole tree. Runs even when lint failed. |
| `review-queue` | boolean | `false` | Keep one rolling issue in sync with `scar lint --review-queue` (see [Review queue](#review-queue)). The calling job must grant `issues: write`. |
| `check-diff` | string | `off` | Check the pull request diff against your scars: `off`, `warn` or `fail` (see [Pull request diff check](#pull-request-diff-check)). Any other value fails the job. |
| `timezone` | string | empty (UTC) | `TZ` used to compare `review_after` dates. |
| `runs-on` | string (JSON) | `'"ubuntu-latest"'` | Runner for every job, as a JSON value: one label or a list. For a self-hosted runner pass `runs-on: '["self-hosted", "linux"]'`. |

#### Pull request diff check

With `check-diff: warn`, the job named `scar diff check` runs `scar check --diff` on the diff of a pull request (base to head) and writes every scar that matches it to the job summary: its number, type, title and the start of its body. It never fails the run. Without it nothing checks the diff, so a pull request can edit code a scar warns about and stay green.

`check-diff: fail` does the same and also fails the job when a violation pattern trips on the lines the pull request adds. It passes `scar check --fail-violations`, so a scar that matches only by path never turns the run red. That needs a `scar-cli` release newer than 0.38.2; on an older pin the job fails with a message saying so.

The check runs on `pull_request` and `pull_request_target` events and passes without checking on any other. Under `pull_request_target` the scars come from the base branch and nothing from the pull request is executed, so a pull request cannot remove the scars it is checked against. The job asks only for `contents: read`.

A called workflow can never have more token permissions than its caller grants. The lint job asks only for `contents: read`. The review queue job asks for nothing and uses the calling job's token as given, so a caller that never enables the queue never has to grant `issues: write`.

For a job you already own, `action.yml` at the repository root is the lint-only building block (`uses: Daily-Nerd/Scar@vX.Y.Z`, inputs `fail-orphans`, `fail-partial-rot`, `symbols`, `version`, `args`). It follows the same pin rule and expects you to check out with `fetch-depth: 0` first. It installs the way the workflow does: scar and every dependency from the `uv.lock` at the ref you pin, verified against its hashes, with a checksum-verified uv, through the same `install-scar.sh`. The `version` input defaults to the release the action ships in and is kept for compatibility: a different value fails with an error, because only the pinned ref has a lock to verify. To run another release, pin the action ref to it.

Checks not offered in CI, and why:

- `scar lint --verify-promotion`: no repository has signing enabled yet, and a runner has no local trust setup for the verifier, so it can never report `verified` there (see [Verifying promotions](#verifying-promotions)).
- `scar lint --fail-firing-review` and `scar stats`: both read the firing log, which lives on each developer's machine and is empty on a CI checkout.

### Signing promotions

`promoted_by` is plain text, so anyone can write a name into it. When `.scars/config.json` names an org, `scar promote` asks a person to prove they are present for every scar it promotes, and refuses to write the scar without that proof. The config is a committed JSON file:

```json
{"org": "your-org-id", "signed_from": 12, "pre_signing": {"3": "uEiA...", "7": "uEiB..."}}
```

`signed_from` is the next free id at the moment you turn signing on. It does not decide which scars need an act (every scar not pinned in `pre_signing` does); it bounds the pins and tells lint where to offer them. Set it when you add the org: `scar lint` and `scar promote` both say what that number is if it is missing, and both refuse a value past the next free id.

`pre_signing` pins the scars that were already active, with no act, when you turned signing on: scar id to record hash. Those are the only scars allowed to go without an act. A low id is not enough, because whoever writes a new scar file picks its id; the pin lives in the reviewed config and names one exact record. For each active scar with no act and an id below `signed_from`, `scar lint` prints the pin to add. A pinned scar whose record is later edited needs a signature again (`scar resign --id N`), and a pin at or after `signed_from` is refused. Under an org, a scar file with no id is an error.

For each scar, promote asks the checker for the current chain head, has the presence signer sign the promoted record (one touch per scar), runs the checker's first-acceptance check once, and only then writes the active file with two new fields: `promotion_act` (the signed act) and `promotion_receipt` (the receipt id the checker returned). The candidate is removed last. Both programs are run from fixed absolute paths, `/Library/Application Support/handsal/bin/handsal-sign` and `/Library/Application Support/handsal/bin/handsal-check`, never through `PATH`, with no environment variable or flag to move them. There is no flag to skip signing, and no org means no signing: promote behaves as before and prints `not signed`.

Before the first prompt, promote checks that both programs exist, that the repository can name its root commit, that the checker has a head, that this machine's key is still enrolled, and that the signer can show every record in full (a record over 2048 bytes or 32 lines is refused). A batch is a guided queue: each scar is signed, accepted and written in turn. A cancel or a failure at scar k leaves scars 1 to k-1 promoted and the rest as candidates, prints `promoted k-1 of n`, and exits 1.

If the checker refuses an act after the person has touched the key, nothing is written. The candidate stays byte for byte, the id is not used up, and the output says the touch was spent and gives the checker's reason as it came. The window an act stays acceptable is fixed at one hour in the code. An organization that allows less answers `validity_too_long` there; the fix is a deliberate change to that constant, not a setting. The receipts of every scar file, archived ones included, are passed to the checker, so one act cannot be reused for a second scar. Signing refuses, before any touch, while a scar file cannot be read (it does not parse, is not valid UTF-8, or cannot be opened), and the refusal names the files; `scar lint` shows each one.

A config that exists but cannot be read is an error, never "no org". `scar lint` also refuses the two ways of turning signing off by editing files, with no verifier needed: a scar that carries a `promotion_act` while the config names no org, and a scar with no act that is not pinned in `pre_signing`. A scar whose act matches its record is signed. When `scar reanchor --apply` or `scar orphan --fix-renames` rewrites the anchors of a signed scar, it signs the new record in place: one touch, and the anchors, notes and new act are written together. If it cannot sign, it refuses and the file is not changed. No flag writes a signed scar unsigned. `scar resign --id N` is for a scar you edited by hand, which leaves its act stale, and for an active scar promoted before signing was on: one touch, and only the act and receipt lines change.

### Verifying promotions

`scar lint --verify-promotion` checks the `promotion_act` of each scar that still injects (active or challenged) (a compact JWS stored in the scar's frontmatter) with the presence verifier and prints one state per scar. Orphaned and archived scars are not listed. Without the flag, `scar lint` behaves exactly as before.

The verifier is run from one fixed path, `/Library/Application Support/handsal/bin/handsal-check`, never through `PATH`, with no environment variable or flag to point it elsewhere. Scar sends it the promoted record bytes (rebuilt from the scar, never read from the act), the repository subject (`<id>-<first 16 hex of the root commit>`) and the organization id. The organization id is the `org` of `.scars/config.json` (see Signing promotions above). The check reads no clock, so an act that has expired since it was signed still verifies: expiry is checked once, when promote runs.

| State | Meaning |
|---|---|
| `verified` | the verifier answered `rechecked: true` |
| `unverified` | no `promotion_act` (every scar promoted before this feature) |
| `not proven: <reason>` | the verifier answered anything else; its reason is shown as it came |
| `not verified: verifier not installed` | nothing at the fixed path |
| `not verified: no org in .scars/config.json` | file missing, invalid, or `org` absent or empty |
| `not verified: repository root commit unavailable` | git cannot name the root commit (not a repo, or no commits) |
| `not verified: verifier failed` | nonzero exit, timeout, or output that is not the expected JSON |

States are reported, never lint errors: the exit code does not change because of them. A CI runner has no local trust setup for the verifier, so it can never produce `verified`; failing lint on that would keep CI red for good. `promoted_by` is never shown as proof.

### Review queue

Orphans, partial rot, symbol drift, unreachable evidence, revivals and passed `review_after` dates all end in a red job or a terminal warning that nobody owns. `scar lint --review-queue` turns them into one markdown checklist, one row per scar, and a scheduled workflow keeps a single rolling issue in sync with it:

```bash
scar lint --review-queue
# - [ ] scar 7 `One anchor alive, one rotted` (`src/live/`): partial rot (dead anchor among live ones). Suggested: `scar reanchor`
```

A scar with a pending amendment candidate gets `amendment pending` on its own row (suggested command: `scar promote <candidate file>`), or `amendment stale (scar changed since the draft)` when the scar changed after the draft (suggested command: `scar amend <id>`, after deleting the candidate). Only the candidate's file name appears, inside a code span.

The output is plain text with no scar bodies, evidence or violation patterns: only id, title, path, state and a suggested command. Every value taken from a scar file (title, path, file name) is wrapped in a code span, so a crafted title cannot ping a user, link an issue or inject HTML when the queue is posted to GitHub; the row prefix is `scar 7`, not `#7`, so it never autolinks. When nothing needs review it prints nothing and exits 0. Scar files with lint errors are listed too, by path, with no lint message text. Exit codes are unchanged: lint still exits 1 when any file has an error, and `--fail-orphans` and friends still apply. The output is capped below GitHub's issue body limit, with a final line saying how many rows were omitted. The firing-log signals (firing review, never fired) are left out on purpose: that log lives on each developer's machine and is empty on a CI checkout.

```yaml
# .github/workflows/scar-review-queue.yml
name: Scar review queue
on:
  schedule:
    - cron: '0 7 * * 1'
  workflow_dispatch:

jobs:
  scar:
    uses: Daily-Nerd/Scar/.github/workflows/scar.yml@vX.Y.Z
    permissions:
      contents: read
      issues: write
    with:
      scar-version: X.Y.Z
      review-queue: true
```

The queue job records lint's exit code instead of failing, the issue is synced, and the last step fails the job when lint did, so CI stays red and the issue stays current. The issue is rewritten from scar's output on every run, never duplicated, closed when the queue is empty and reopened when it is not. Its visibility follows the repository's: on a public repo the titles and file paths in the checklist are public too. The same call also runs the lint gate with the inputs above, so a scheduled run reports orphans even on weeks with no pull requests.

A `review_after` date is compared against the local date of the machine running the command, so a CI runner evaluates it in its own time zone, which is UTC on GitHub-hosted runners. Near midnight that can list a scar a few hours before `scar status` does on a developer's machine. If your team wants CI to match its calendar, pass the `timezone` input:

```yaml
    with:
      review-queue: true
      timezone: America/Mexico_City   # example value: use your team's zone
```

## Machine-readable docs

Agents reading these docs programmatically: fetch [`/llms.txt`](pathname:///Scar/llms.txt) for a plain-text index of every page with stable URLs, plus the changelog.
