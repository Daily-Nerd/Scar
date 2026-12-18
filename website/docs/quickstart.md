---
sidebar_position: 2
title: Quickstart
description: Install to first firing scar in five minutes.
---

# Quickstart

## Install

```bash
uv tool install scar-cli   # or: pipx install scar-cli
```

Symbol anchors (function/class names that survive file moves) need the tree-sitter extra; without it they silently don't resolve and only `scar lint` warns:

```bash
uv tool install "scar-cli[symbols]"
```

The parser and agent-hook hot path are stdlib-only; the human-facing CLI adds `rich` + `rich-argparse` for formatted output. Python ≥ 3.10.

## First scar

```bash
cd your-repo
scar init                  # creates .scars/ with a template, README, and a seeded example candidate
```

Write your first scar by copying the template into `candidates/`:

```bash
cp .scars/template.md .scars/candidates/redis-sessions.md
$EDITOR .scars/candidates/redis-sessions.md
```

Validate and promote: promotion is the human review gate that turns a candidate into an active, firing scar:

```bash
scar lint                        # validate format
scar promote redis-sessions.md   # candidate -> active
```

## Daily commands

```bash
scar check src/auth/       # which scars are anchored here? (--exit-code for CI)
scar check src/auth/ --overlap   # also scars anchored inside that directory
scar sweep                 # run every violation: regex over the whole tree (read-only)
scar why src/auth/         # full history of pain for a path
scar status                # repo health: active / orphaned / challenged / expiring
scar harvest               # mine git history for candidate scars
scar harvest --write 5     # render the top 5 candidates as reviewable drafts
```

## Wire an agent

For Claude Code, the hook injects relevant scars into the agent's context *before* it edits an anchored file:

```bash
scar hook install
scar hook status
```

Hooks are advisory, never blocking, and installed only by this explicit command. `scar hook uninstall` stops all automatic injection while keeping `.scars/` intact.

Then give the agent the authoring skill, so the scars it drafts arrive as well-formed candidates:

```bash
scar skill install
```

It writes the scar-authoring skill (when a lesson deserves a scar, the candidates-only write path, the frontmatter and regex rules that silently break a scar) to the skills directory of each host it detects, asking which ones first. The Claude Code plugin already ships the skill, so the command skips Claude when the plugin is present. See [where it writes](./agents.md#where-scar-skill-install-writes) for which hosts are confirmed to load it, and re-run it after an upgrade: the installed skill is a static copy.

Windsurf gets the same push injection through Cascade hooks, with one bounced action per firing, since Cascade has no non-blocking channel into the model:

```bash
scar hook install --runtime windsurf
```

For every other runtime (MCP hosts, Codex, Cursor, opencode, plain git), see [Agent integration](./agents.md).

## Knowledge lifecycle

Nothing expires automatically; retiring knowledge is a decision someone makes with a command, and each one records who ran it in the scar's evidence note (`--reviewer`, else your git user name). That record is advisory: only a signed scar needs a presence touch.

```bash
scar challenge 3 --reason "vendor fixed the rate limiter"   # dispute: still fires, marked disputed
scar reactivate 3 --reason "limiter still bites under load" # dispute resolved: fires again as active
scar archive 3 --reason "confirmed fixed upstream"          # retire: never fires again, history kept
scar archive redis-sessions.md --reason "obsolete"          # retire a candidate in place; promote will refuse it
```

`scar lint` and `scar status` surface any scar whose `review_after` date has passed.
