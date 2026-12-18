<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Daily-Nerd/Scar/main/website/static/img/scar-wordmark-scar.svg">
    <img alt="scar" src="https://raw.githubusercontent.com/Daily-Nerd/Scar/main/website/static/img/scar-wordmark-ink.svg" height="56">
  </picture>
</p>

<p align="center">
  <strong>Pin what went wrong to the code it went wrong in.</strong><br>
  <a href="https://daily-nerd.github.io/Scar/">Docs</a> ·
  <a href="https://daily-nerd.github.io/Scar/docs/quickstart">Quickstart</a> ·
  <a href="https://daily-nerd.github.io/Scar/docs/changelog">Changelog</a> ·
  <a href="https://pypi.org/project/scar-cli/">PyPI</a>
</p>

> Git records what your codebase **is**. Nothing records what it **refused to be**.

Scar is a git-native system for capturing, anchoring, and enforcing the *negative knowledge* of a codebase (the dead ends, the load-bearing weirdness, the invisible tripwires) and surfacing it at the exact moment someone, human or AI agent, is about to step on it. Every codebase is a battlefield where the bodies have been removed. Scar puts the markers back.

## How it works

Scars are small YAML+Markdown files in `.scars/`, tracked in git and reviewed in PRs. Each one is **anchored** to code through paths, tree-sitter symbols, diff-scoped patterns or commands, never line numbers. A pre-edit hook injects the relevant scars into an agent's context at the moment of action, and an optional `violation:` regex is a post-edit tripwire that makes compliance measurable. It is advisory by default. Agents and `scar harvest` only write candidates; a human promotes them.

There are three kinds:

| Type | Meaning | Example |
|------|---------|---------|
| `deadend` | We tried X. It failed because Y. Don't retry unless Z changes. | "We tried Redis for session storage in 2024-03. Eviction under memory pressure logged users out mid-checkout. Don't retry unless sessions become re-derivable." |
| `fence` | This code looks wrong. It is intentional. Here's why. | "Yes, this retry loop sleeps 7 seconds, not 5. The upstream vendor's rate limiter has a 6-second window they don't document." |
| `landmine` | Changing A breaks B in a way nothing in the code tells you. | "The CSV export in `reports/` depends on the column order of this SELECT. Reorder it and Finance's reconciliation pipeline silently corrupts." |

## Why agents need it

AI agents write a growing share of all code, and they have **zero hallway memory**. They see a weird retry loop and "clean it up." They re-add the library that was removed after a data-corruption incident. Across thousands of sessions they retry approaches that already failed, because the repository only records positive space. As agents write more of the code, that knowledge stops reaching human memory too.

Agents also remove the old blocker of every knowledge-capture system, **authorship cost**. Nobody writes documentation after a failure, but an agent that just abandoned an approach can write a `deadend` candidate in milliseconds, at the moment it has the most context.

## Install

```bash
uv tool install scar-cli   # or: pipx install scar-cli
```

Symbol anchors (function and class names that survive file moves) need the tree-sitter extra. Without it they silently don't resolve, and only `scar lint` warns:

```bash
uv tool install "scar-cli[symbols]"
```

Python 3.10 or newer. The parser and the agent hook hot path are stdlib-only; the human-facing CLI adds `rich` and `rich-argparse` for formatted output.

## Quickstart

```bash
cd your-repo
scar init                        # creates .scars/ with template + seeded example
cp .scars/template.md .scars/candidates/redis-sessions.md
$EDITOR .scars/candidates/redis-sessions.md
scar lint                        # validate format
scar promote redis-sessions.md   # human review gate: candidate -> active
scar amend 7                     # draft a change to an active scar (status: amendment); promote applies it in place
scar hook install                # detects installed hosts, asks which to wire (--all, --runtime X)
scar skill install               # same detection, for the scar-authoring skill
scar hook status                 # every host with the channel that serves it (settings, plugin, none)
```

To answer from one repo's store while your working directory is elsewhere, put `--root` before the subcommand: `scar --root DIR check src/auth/`. It pins `DIR/.scars`, never searches upward, and refuses paths that resolve outside `DIR`. `scar check src/auth/ --overlap` also reports scars anchored inside a directory. Details are in SPEC section 9.14.

`scar skill install` writes the scar-authoring skill, which teaches an agent to draft good candidates, to a native path for Claude Code, Codex, Cursor, opencode, or Windsurf. Claude Code is the one confirmed to load it; the others follow vendor documentation and are unverified. The [per-host table](https://daily-nerd.github.io/Scar/docs/agents#where-scar-skill-install-writes) says which is which.

**Claude Code users:** the marketplace plugin ships the hooks and the scar-authoring skill together. `scar hook install` and `scar skill install` see the plugin and skip Claude unless you pass `--runtime claude --force`.

**Codex users:** run `scar hook install --runtime codex`, then open `/hooks` in Codex to review and trust the entries. The hooks push matching scars before `Bash` and `apply_patch` calls and report post-patch `violation:` tripwires without blocking. The plugin no longer carries Codex hook definitions; the installer is the one path.

> [!NOTE]
> The installed skill is a static copy. Re-run `scar skill install` after upgrading a manual install.

The [quickstart](https://daily-nerd.github.io/Scar/docs/quickstart) has the full walkthrough and lifecycle commands, and [agent integration](https://daily-nerd.github.io/Scar/docs/agents) covers Windsurf/Cascade hooks, the MCP server and `scar draft-check`.

## CI and pre-commit

Scar ships a `.pre-commit-hooks.yaml` (repo root) for one-line adoption via [pre-commit](https://pre-commit.com/):

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/Daily-Nerd/Scar
    rev: v0.11.0  # pin a release-please tag; see the repo's releases
    hooks:
      - id: scar-lint    # validates every scar; fails on orphan-detected
      - id: scar-check   # blocks a commit that touches anchored code (#106 gate)
```

Both hooks assume `.scars/` already exists (`scar init`). `language: python` installs this package into pre-commit's own isolated venv, so the machine running the hook needs no separate `scar` install.

For GitHub Actions, call the reusable workflow instead of copying YAML. It runs `scar lint --fail-orphans` by default, and can add `scar sweep` and the rolling review queue:

```yaml
jobs:
  scar:
    uses: Daily-Nerd/Scar/.github/workflows/scar.yml@vX.Y.Z   # a release tag, or its full commit SHA
    with:
      scar-version: X.Y.Z   # required: the same release as the ref
```

The ref and `scar-version` are the pin, so the gate only changes when you change those two lines. Inputs and permissions are in the [CI docs](https://daily-nerd.github.io/Scar/docs/agents#reusable-workflow).

To add the lint gate to a job you already own, use the composite action (`action.yml`, repo root). Same pin rule and the same hash-verified install (the ref decides the scar release), and check out with full history first:

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0   # evidence-reachability checks need history
- uses: Daily-Nerd/Scar@vX.Y.Z
  with:
    fail-orphans: 'true'        # default; set 'false' to only fail on parse errors
    fail-partial-rot: 'false'   # opt in; also fail when a scar has a dead anchor among live ones
    symbols: 'true'             # default; installs the [symbols] extra so symbol anchors are checked
```

`scar lint --review-queue` prints a markdown checklist of scars that need a human (orphans, partial rot, symbol drift, unreachable evidence, passed `review_after`), empty when there are none. The docs have a scheduled-workflow recipe that keeps one rolling issue in sync with it: see [review queue](https://daily-nerd.github.io/Scar/docs/agents#review-queue).

## Quality discipline

- **Candidates vs active:** agents and `scar harvest` only ever write to `.scars/candidates/`. A human promotes with `scar promote`, and nothing enters active enforcement without that review.
- **Amending an active scar:** `scar amend <id>` writes a file with `status: amendment` that carries the scar's current fields. Edit it, then `scar promote` shows the diff of the live scar and asks y/N before changing it in place (`--yes` skips the question and still prints the diff; without a terminal it refuses without `--yes`). Id, file name, status and history stay. A CLI older than the release that added this refuses an amendment file instead of promoting it, so update that CLI to use amendments.
- **Expiry conditions:** every scar can declare when it stops being true ("valid until sessions are re-derivable"). Stale knowledge is a bug.
- **Validated in use, honestly:** a 14-day agent auto-authorship trial ([protocol and findings](experiments/auto-authorship/)) kept 3 of the drafter's candidates after human review, including one that caught a real parser bug in this repo and fired on the exact edit that fixed it. The trigger heuristic also fired falsely on 2 of its 4 firings, which is why it was retuned to revert-language only. Candidates that reached review were kept at a high rate; the trigger needed work. Both numbers are in the findings file.

## Read more

- [Docs site](https://daily-nerd.github.io/Scar/): [concepts](https://daily-nerd.github.io/Scar/docs/concepts), [measurement methodology](https://daily-nerd.github.io/Scar/docs/methodology), [agent integration](https://daily-nerd.github.io/Scar/docs/agents). AI agents can start from [llms.txt](https://daily-nerd.github.io/Scar/llms.txt).
- [SPEC.md](SPEC.md): scar format, anchoring model, CLI surface, agent integration

## Status

> [!IMPORTANT]
> Working software, shared as-is. This is personal infrastructure published as a gift to the OSS community, not a product. Issues and PRs are welcome and read with interest, but there is no support SLA and no roadmap promise.

The CLI runs daily across the author's repos, where it has already caught real bugs. `.scars/` in this repo holds live examples. MIT licensed.
