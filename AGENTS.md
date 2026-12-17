# AGENTS.md

## Project Overview

Scar records negative knowledge for a repository: failed approaches
(`deadend`), intentional weirdness (`fence`), and non-obvious coupling
(`landmine`). Scars live in `.scars/` as Markdown files with mandatory YAML
frontmatter.

## Agent Contract

- Before editing anchored code, query Scar with `scar inject --path <path>` or,
  when you have a diff, `scar inject --diff <unified-diff>`.
- Honor injected scars unless the user explicitly overrides them.
- New scars always start in `.scars/candidates/`; never write directly to
  active `.scars/*.md` files.
- A human promotes candidates with `scar promote`.
- To change an active scar, run `scar amend <id>` and edit the amendment file (`status: amendment`) it writes; never edit the active file. `scar promote` shows the diff and asks before applying it. `scar_draft` refuses `amends`.
- Do not silently ignore broken scar files. Run `scar lint` when changing scar
  format, parsing, promotion, lifecycle, or candidate-writing behavior.

## Authoring scars

When you abandon an approach (deadend), keep intentional-looking weirdness
(fence), or discover non-obvious coupling (landmine), record it as a scar.
The full authoring contract, qualification criteria, the candidates-only write
path, mandatory YAML frontmatter, and the regex over-escaping trap, is packaged
as the `scar-authoring` skill.

- **Claude Code, Codex, Cursor, opencode, Windsurf:** `scar skill install`
  detects which of those hosts are on the machine and writes the skill to each
  one's native skills directory. On Claude Code the plugin is the recommended
  route and carries the same skill. The per-host destination table is in
  [website/docs/agents.md](website/docs/agents.md).
- **MCP agents (Cursor/Windsurf/opencode):** the `scar_draft` tool enforces the
  candidates-only path and lints before writing; its description carries the
  digest.
- **Any runtime / manual:** run `scar agent skill` to print the full skill body
  and load it into context. The canonical file is
  `src/scar/skills/scar-authoring/SKILL.md`.

## Agent Integrations

- MCP-capable agents can launch the local server with `scar mcp` (newline-delimited JSON stdio per the MCP spec; fixed in [#162](https://github.com/Daily-Nerd/Scar/issues/162)).
- Windsurf also gets push injection: `scar hook install --runtime windsurf` wires Cascade's `pre_write_code` / `pre_run_command` / `post_write_code` to `scar cascade-hook`, which blocks a matching action once so the scar reaches the agent ([#197](https://github.com/Daily-Nerd/Scar/issues/197)).
- Integration snippets are available with:
  - `scar agent config codex`
  - `scar agent config cursor`
  - `scar agent config opencode`
  - `scar agent config windsurf`
- Check local readiness with `scar agent doctor`.

## Development Commands

- Run tests: `uv run pytest`
- Run focused tests: `uv run pytest tests/test_cli.py tests/test_match.py`
- Lint scars: `uv run scar lint`

## Repository Rules

- Do not add AI attribution or `Co-Authored-By` lines to commits.
- Use conventional commit messages.
- Do not build after changes.
- Keep the parser and hook hot-path stdlib-only. The human-facing CLI takes a
  deliberate exception: `rich` + `rich-argparse` for formatted output. Any
  further runtime dependency needs a strong architectural reason and
  tests/docs updated with the tradeoff.
