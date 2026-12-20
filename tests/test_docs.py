import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def test_agents_md_documents_authoring_skill_access():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "scar agent skill" in text
    assert "scar-authoring" in text


def test_readme_documents_plugin_and_cli_install():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "scar skill install" in text
    assert "Codex users" in text
    assert "/hooks" in text


def test_agents_doc_documents_the_cascade_hook_install():
    """Push injection is no longer Claude Code-only — the runtime claims in
    the docs have to say so, or adopters keep wiring MCP-only."""
    text = (ROOT / "website" / "docs" / "agents.md").read_text(encoding="utf-8")
    assert "scar hook install --runtime windsurf" in text
    assert "Restricted Mode" in text


def test_agents_doc_documents_native_codex_hooks_and_trust():
    """#246: the plugin's hooks.json is not materialized into every Codex
    install, so the docs must lead with the installer, not the plugin. And
    Codex skips untrusted hooks SILENTLY — a doc that omits that ships users
    an install they cannot tell is dead."""
    text = (ROOT / "website" / "docs" / "agents.md").read_text(encoding="utf-8")
    assert "## Codex (native hooks)" in text
    assert "scar hook install --runtime codex" in text
    assert "~/.codex/hooks.json" in text
    assert "Bash" in text and "apply_patch" in text
    assert "/hooks" in text
    assert "silently" in text


# --- #449: one versioned CI entry point -------------------------------------
#
# Consumers used to copy a workflow out of the docs, and each copy drifted on
# its own (different pins, missing --fail-orphans). The invariant these tests
# hold: the reusable workflow is the only definition of Scar's CI gate, the docs
# point at it by name and describe its inputs, and nothing pastes an install
# recipe again. Parsing is a small indentation walker, not PyYAML, to keep the
# test suite stdlib-only.

WORKFLOW = ROOT / ".github" / "workflows" / "scar.yml"
ACTION = ROOT / "action.yml"
AGENTS_DOC = ROOT / "website" / "docs" / "agents.md"


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _significant(line: str) -> bool:
    body = line.strip()
    return bool(body) and not body.startswith("#")


def _yaml_block(lines: list[str], key: str, start: int, end: int, parent: int):
    """(first, stop, indent) of the block under ``key``, a direct child of the
    mapping that spans lines[start:end] at an indent deeper than ``parent``."""
    child = None
    for i in range(start, end):
        line = lines[i]
        if not _significant(line):
            continue
        indent = _indent(line)
        if indent <= parent:
            break
        if child is None:
            child = indent
        if indent == child and line.strip().split(":", 1)[0].strip("'\"") == key:
            stop = i + 1
            while stop < end and not (
                _significant(lines[stop]) and _indent(lines[stop]) <= indent
            ):
                stop += 1
            return i + 1, stop, indent
    raise AssertionError(f"key {key!r} not found")


def _yaml_path(text: str, *keys: str):
    lines = text.splitlines()
    start, end, indent = 0, len(lines), -1
    for key in keys:
        start, end, indent = _yaml_block(lines, key, start, end, indent)
    return lines, start, end, indent


def _scalar(raw: str) -> str:
    return raw.split(" #", 1)[0].strip().strip("'\"")


def _inputs(path: Path, *keys: str) -> dict[str, dict[str, str]]:
    """Direct children of the ``inputs`` mapping, each with its scalar fields."""
    lines, start, end, _ = _yaml_path(path.read_text(encoding="utf-8"), *keys)
    found: dict[str, dict[str, str]] = {}
    child = field = None
    current = None
    for line in lines[start:end]:
        if not _significant(line):
            continue
        depth = _indent(line)
        if child is None:
            child = depth
        name, _, rest = line.strip().partition(":")
        if depth == child:
            current = found.setdefault(name, {})
            field = None
            continue
        if field is None:
            field = depth
        # Deeper lines are the body of a folded scalar (description: >-).
        if current is not None and depth == field:
            current[name] = _scalar(rest)
    return found


def _run_blocks(path: Path) -> list[str]:
    """Every ``run:`` script in a workflow or action file, inline or block."""
    lines = path.read_text(encoding="utf-8").splitlines()
    blocks = []
    for i, line in enumerate(lines):
        body = line.strip()
        if body.startswith("- "):
            body = body[2:]
        if not body.startswith("run:"):
            continue
        value = body[len("run:"):].strip()
        if value and value[0] not in "|>":
            blocks.append(value)
            continue
        column = line.index("run:")
        script = []
        for nxt in lines[i + 1:]:
            if nxt.strip() and _indent(nxt) <= column:
                break
            script.append(nxt)
        blocks.append("\n".join(script))
    return blocks


def _workflow_inputs() -> dict[str, dict[str, str]]:
    return _inputs(WORKFLOW, "on", "workflow_call", "inputs")


def _release_version() -> str:
    manifest = json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
    return manifest["."]


def _docs_section(start: str, stop: str) -> str:
    text = AGENTS_DOC.read_text(encoding="utf-8")
    assert start in text, f"agents.md lost its {start!r} section"
    return text.split(start, 1)[1].split(stop, 1)[0]


def test_reusable_workflow_offers_the_issue_inputs():
    inputs = _workflow_inputs()
    assert set(inputs) >= {
        "scar-version",
        "from-checkout",
        "fail-orphans",
        "fail-partial-rot",
        "sweep",
        "review-queue",
        "check-diff",
    }
    assert inputs["fail-orphans"]["default"] == "true"
    for name in ("fail-partial-rot", "sweep", "review-queue"):
        assert inputs[name]["default"] == "false", name


def test_docs_inputs_table_matches_the_reusable_workflow():
    """The docs table and the workflow must name the same inputs, both ways:
    an input missing from the table is undocumented, a row missing from the
    workflow is a promise the workflow rejects at call time."""
    section = _docs_section("### Reusable workflow", "\n### ")
    documented = set(re.findall(r"(?m)^\|\s*`([a-z][a-z0-9-]*)`\s*\|", section))
    assert documented == set(_workflow_inputs()), (
        "website/docs/agents.md inputs table and .github/workflows/scar.yml "
        "disagree: update whichever is stale"
    )


def test_docs_point_at_the_versioned_workflow_not_a_pasted_recipe():
    """#449: the docs reference the reusable workflow by tag. A pasted install
    recipe is the drift this replaced, so it must not come back."""
    ci = _docs_section("## CI", "## Machine-readable")
    assert "uses: Daily-Nerd/Scar/.github/workflows/scar.yml@v" in ci
    assert "issues: write" in ci
    assert "SHA" in ci
    for path in [ROOT / "README.md", *sorted((ROOT / "website" / "docs").rglob("*.md"))]:
        text = path.read_text(encoding="utf-8")
        for recipe in ("uvx --from scar-cli", "pip install scar-cli", "Daily-Nerd/Scar@main"):
            assert recipe not in text, f"{path.relative_to(ROOT)} pastes {recipe!r}"


def test_docs_say_which_checks_are_not_offered_in_ci():
    ci = _docs_section("## CI", "## Machine-readable")
    not_offered = ci.split("not offered in CI", 1)
    assert len(not_offered) == 2, "the CI docs must list what is not offered and why"
    assert "--verify-promotion" in not_offered[1]
    assert "--fail-firing-review" in not_offered[1]
    assert "\u2014" not in ci


def _extra_files() -> dict[str, str | None]:
    config = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
    return {
        entry["path"]: entry.get("type")
        for entry in config["packages"]["."]["extra-files"]
        if isinstance(entry, dict)
    }


def test_release_please_never_rewrites_files_under_dot_github():
    """GitHub never lets GITHUB_TOKEN write under .github/workflows/, and
    release-please runs with that token. One such path in extra-files makes
    every release run fail with `Error adding to tree` (#449, PR #450). Keep
    version pins for those files out of release-please's hands."""
    for path in _extra_files():
        assert not path.startswith(".github/"), (
            f"{path} is in release-please extra-files, but GITHUB_TOKEN cannot "
            "write workflow files, so every release run would fail"
        )


def test_reusable_workflow_needs_exactly_one_scar_source():
    """The workflow cannot carry a release-managed default (the token cannot
    write it). A caller names a release with scar-version, or runs the checkout
    itself with from-checkout. Neither input may satisfy the guard alone, and
    every job runs the guard before it installs anything."""
    inputs = _workflow_inputs()
    version = inputs["scar-version"]
    assert version["required"] == "false"
    assert "default" not in version
    assert inputs["from-checkout"]["type"] == "boolean"
    assert inputs["from-checkout"]["default"] == "false"
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "x-release-please-version" not in text
    assert "uvx" not in text, "scar installs from the hash-verified lock only (#520)"
    assert text.count("Choose the scar source") == 1, "one guard, owned by one job"
    jobs = text.split("\njobs:\n", 1)[1]
    sections = re.split(r"(?m)^  (?=[a-z][a-z-]*:\n)", jobs)[1:]
    by_name = {s.split(":", 1)[0]: s for s in sections}
    assert "source" in by_name, "the source job owns the guard"
    assert "Choose the scar source" in by_name["source"]
    users = [n for n, s in by_name.items() if "Install scar (hash-verified)" in s]
    assert len(users) >= 2, "expected the lint and review-queue jobs"
    for name in users:
        assert "needs: source" in by_name[name], name


def test_reusable_workflow_guard_rejects_both_and_neither():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "exactly one of scar-version or from-checkout" in text


def test_scar_gates_itself_at_head_with_no_hand_bumped_version():
    """Scar's own callers of the local reusable workflow run the checkout and
    never carry a version number, so nothing under .github/workflows/ needs a
    bump per release."""
    callers = 0
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        if "uses: ./.github/workflows/scar.yml" not in text:
            continue
        callers += 1
        assert "scar-version" not in text.replace("(no scar-version)", ""), path.name
        assert "from-checkout: true" in text, path.name
    assert callers >= 1


def test_release_run_blocks_interpolate_nothing():
    """Values reach release.yml's shell through env:, never ${{ }} inside run:."""
    path = ROOT / ".github" / "workflows" / "release.yml"
    assert not any("${{" in block for block in _run_blocks(path))


def test_release_does_not_work_around_the_run_approval_gate():
    """A release PR with no check runs is parked at the Actions run-approval
    gate (scar 0015), and a person approves the runs. Dispatching CI from
    release.yml did not clear that gate (#460 follow-up), so it must not come
    back as a workaround."""
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "gh workflow run" not in release
    assert "actions: write" not in release


def _job_runners() -> dict[str, str]:
    """Raw ``runs-on`` value of every job in the reusable workflow."""
    lines, start, end, _ = _yaml_path(WORKFLOW.read_text(encoding="utf-8"), "jobs")
    runners: dict[str, str] = {}
    child = job = None
    for line in lines[start:end]:
        if not _significant(line):
            continue
        depth = _indent(line)
        if child is None:
            child = depth
        name, _, rest = line.strip().partition(":")
        if depth == child:
            job = name
            runners[job] = ""
        elif depth == child + 2 and name == "runs-on":
            runners[job] = rest.split(" #", 1)[0].strip()
    return runners


def test_reusable_workflow_never_decides_the_callers_runner():
    """#454: callers on self-hosted runners could not adopt the workflow while
    its jobs hard-coded ubuntu-latest. The invariant is that no job picks the
    infrastructure, so this walks every job: a third job cannot slip one in."""
    runners = _job_runners()
    assert len(runners) >= 2, "expected the lint and review-queue jobs"
    for job, value in runners.items():
        assert value == "${{ fromJSON(inputs.runs-on) }}", (
            f"job {job!r} must take runs-on from the runs-on input, got {value!r}"
        )


def test_runs_on_input_defaults_to_the_hosted_runner_as_json():
    """The input is a JSON string so one input carries a label or a list. The
    default must parse to the old hard-coded runner (no change for callers)."""
    spec = _workflow_inputs()["runs-on"]
    assert spec["type"] == "string"
    assert spec["required"] == "false"
    raw = re.search(
        r"(?m)^      runs-on:\n(?:        .*\n)*?        default: (.+)$",
        WORKFLOW.read_text(encoding="utf-8"),
    )
    assert raw, "runs-on input has no default"
    assert json.loads(raw.group(1).strip().strip("'")) == "ubuntu-latest"


def test_action_version_defaults_to_the_release_that_ships_the_file():
    """action.yml sits outside .github/, so release-please keeps its default
    current (and this test fails on a release PR that missed it)."""
    version = _release_version()
    assert _inputs(ACTION, "inputs")["version"]["default"] == version
    assert _extra_files().get("action.yml") == "generic"
    marked = [
        line
        for line in ACTION.read_text(encoding="utf-8").splitlines()
        if "x-release-please-version" in line
    ]
    assert len(marked) == 1 and version in marked[0]


def test_docs_examples_pin_scar_version_to_their_own_ref():
    """Every docs example of the reusable workflow passes scar-version, and it
    is the same release as the @vX.Y.Z ref in that example."""
    seen = 0
    for path in [ROOT / "README.md", AGENTS_DOC]:
        text = path.read_text(encoding="utf-8")
        for block in re.findall(r"```yaml\n(.*?)```", text, re.S):
            ref = re.search(r"scar\.yml@(v[0-9A-Za-z.]+)", block)
            if not ref:
                continue
            seen += 1
            version = re.search(r"scar-version:\s*['\"]?([0-9A-Za-z.]+)", block)
            assert version, f"{path.name}: example at {ref.group(0)} omits scar-version"
            assert f"v{version.group(1)}" == ref.group(1), path.name
    assert seen >= 3


def test_run_scripts_never_expand_expressions():
    """Inputs reach shell through env:, never as ${{ }} text spliced into a
    script, where a value is parsed as code."""
    for path in (WORKFLOW, ACTION):
        blocks = _run_blocks(path)
        assert blocks, f"no run: steps found in {path.name}"
        for block in blocks:
            assert "${{" not in block, f"{path.name} expands an expression in shell:\n{block}"


def test_reusable_workflow_keeps_the_review_queue_contract():
    """#359/#367 carried over from the pasted recipe: the issue sync is not
    skipped by lint's exit code, gh failures are not swallowed, and the job
    still fails when lint did."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "fetch-depth: 0" in text
    assert "issues: write" in text
    assert "lint --review-queue" in text
    assert "set +e" in text and "status=$?" in text
    assert "2>/dev/null" not in text and "|| true" not in text
    assert "Review queue is empty." in text
    assert "\u2014" not in text


def test_scar_dogfoods_its_own_gate():
    """Scar's CI is at least as strict as what it tells consumers to run, and
    its review queue runs through the reusable workflow it publishes."""
    queue = (ROOT / ".github" / "workflows" / "scar-review-queue.yml").read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/scar.yml" in queue
    assert "review-queue: true" in queue
    assert "from-checkout: true" in queue
    assert "uvx" not in queue
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "uv run --extra symbols scar lint --fail-orphans" in ci
    assert "uv run --extra symbols scar sweep --exit-code" in ci
    # The diff check runs on Scar's own PRs before any caller depends on it.
    assert "check-diff: ${{ matrix.sweep && 'warn' || 'off' }}" in ci
    # The lint-only action runs here too, from this checkout, so its install
    # is exercised on every PR before a release pins it.
    assert re.search(r"^\s+- uses: \./\s*$", ci, re.M)
    assert "needs.action.result" in ci
    assert re.search(r"^\s+needs: \[[^\]]*\baction\b[^\]]*\]", ci, re.M)


SITE_CONFIG = ROOT / "website" / "docusaurus.config.ts"
STATIC = ROOT / "website" / "static"


def _config_text() -> str:
    return SITE_CONFIG.read_text(encoding="utf-8")


def _base_url() -> str:
    m = re.search(r"^const baseUrl = '([^']*)';", _config_text(), re.M)
    assert m, "docusaurus.config.ts must declare the base path once, as const baseUrl"
    return m.group(1)


def test_site_base_path_is_written_once():
    """Head links and the manifest derive from baseUrl, so moving the site
    cannot leave one asset path pointing at the old location."""
    base = _base_url()
    assert _config_text().count(f"'{base}") == 1
    manifest = (STATIC / "site.webmanifest").read_text(encoding="utf-8")
    assert base not in manifest


def _licence_from_pyproject() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^license\s*=\s*\{\s*text\s*=\s*"([^"]+)"', text, re.M)
    assert m, "pyproject.toml declares no license text"
    return m.group(1)


def test_licence_source_files_agree():
    first = (ROOT / "LICENSE").read_text(encoding="utf-8").splitlines()[0]
    assert first.strip() == f"{_licence_from_pyproject()} License"


def test_site_footer_names_the_licence_the_repo_ships():
    licence = _licence_from_pyproject()
    m = re.search(r"copyright:\s*'([^']*)'", _config_text())
    assert m, "footer copyright line not found in docusaurus.config.ts"
    footer = m.group(1)
    assert licence in footer, f"footer {footer!r} does not name {licence}"
    others = {"MIT", "Apache-2.0", "BSD-3-Clause", "GPL-3.0", "AGPL-3.0", "MPL-2.0"} - {licence}
    assert not [o for o in others if o in footer], f"footer names a different licence: {footer!r}"


def _site_asset_refs() -> list[str]:
    text = _config_text()
    refs = re.findall(r"\b(?:favicon|src|srcDark|image):\s*'([^']+)'", text)
    refs += re.findall(r"href:\s*`\$\{baseUrl\}([^`]+)`", text)
    return refs


def test_site_config_asset_paths_exist_under_static():
    refs = [r for r in _site_asset_refs() if not r.startswith("http")]
    assert len(refs) >= 6, f"expected favicon, logo pair, social card and head links, got {refs}"
    missing = [r for r in refs if not (STATIC / r.lstrip("/")).is_file()]
    assert not missing, f"config points at files missing from website/static: {missing}"


def test_site_uses_the_wordmark_logo_and_large_social_card():
    text = _config_text()
    assert "srcDark" in text
    assert "scar-wordmark-ink.svg" in text and "scar-wordmark-scar.svg" in text
    assert "summary_large_image" in text


def test_web_manifest_icons_exist_under_static():
    manifest = json.loads((STATIC / "site.webmanifest").read_text(encoding="utf-8"))
    assert manifest["icons"]
    for icon in manifest["icons"]:
        # Relative to the manifest, so the icons follow the site's base path.
        assert not icon["src"].startswith(("/", "http")), icon["src"]
        assert (STATIC / icon["src"]).is_file(), icon["src"]


def test_site_css_has_no_legacy_red_and_uses_the_accent_tokens():
    css = (ROOT / "website" / "src" / "css" / "custom.css").read_text(encoding="utf-8").lower()
    assert "#a83240" not in css and "#e07683" not in css
    assert "#7a3040" in css and "#de8f86" in css


# --- #469: public copy carries no em-dash ------------------------------------

EM_DASH = "—"
SITE = ROOT / "website"


# Written at build time from other files (gitignored). Their sources are
# checked instead: CHANGELOG.md history is release-please's and stays verbatim,
# and the front page's scars are checked in test_front_page_scars_show_no_em_dash.
GENERATED = [SITE / "docs" / "changelog.md", SITE / "src" / "generated"]


def _public_copy() -> list[Path]:
    """README and every source file of the docs site that a reader sees."""
    files = [ROOT / "README.md", STATIC / "llms.txt"]
    for folder in (SITE / "docs", SITE / "src"):
        files += sorted(
            p for p in folder.rglob("*")
            if p.is_file()
            and p.suffix in {".md", ".mdx", ".tsx", ".ts", ".css", ".json"}
            and not any(p == g or g in p.parents for g in GENERATED)
        )
    return files


ROOT_DOCS = ["SPEC.md", "SCAR-FORMAT.md", "AGENTS.md", "CONTRIBUTING.md"]


def _published_files(root: Path) -> set[Path]:
    """Files git publishes: tracked, plus new ones that are not ignored.

    Public copy is what a reader gets from the repository, so a git-ignored
    local file (experiment run output) is not part of it. Fails loudly when git
    cannot answer; guessing from the file system is how ignored files got in.
    """
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True, capture_output=True,
    ).stdout.decode("utf-8")
    return {root / name for name in out.split("\0") if name}


def _house_style_copy() -> list[Path]:
    """Public copy plus the root docs and every text file under experiments/."""
    published = _published_files(ROOT)
    files = _public_copy() + [ROOT / name for name in ROOT_DOCS]
    files += sorted(
        p for p in (ROOT / "experiments").rglob("*")
        if p in published and p.suffix in {".md", ".py", ".txt"} and "__pycache__" not in p.parts
    )
    return files


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_ignored_files_are_not_public_copy(tmp_path):
    """Public copy is what git publishes: tracked files, and new files not ignored."""
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("runs/\n", encoding="utf-8")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "out.md").write_text("a " + EM_DASH + " b\n", encoding="utf-8")
    (tmp_path / "doc.md").write_text("a " + EM_DASH + " b\n", encoding="utf-8")
    (tmp_path / "new.md").write_text("fresh\n", encoding="utf-8")
    _git(tmp_path, "add", ".gitignore", "doc.md")
    published = _published_files(tmp_path)
    assert tmp_path / "doc.md" in published
    assert tmp_path / "new.md" in published
    assert tmp_path / "runs" / "out.md" not in published


def test_published_files_fails_loudly_without_git(tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        _published_files(tmp_path)  # not a git repository


def test_public_copy_has_no_em_dash():
    offenders = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in _house_style_copy()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if EM_DASH in line
    ]
    assert not offenders, "em-dash in public copy:\n" + "\n".join(offenders)


# --- #469: one install sequence ----------------------------------------------
#
# The install steps were typed by hand in three places and drifted: the
# quickstart never mentioned `scar skill install`. The front page renders
# website/src/data/install-steps.json; the two Markdown copies are held to it.

INSTALL_STEPS = SITE / "src" / "data" / "install-steps.json"
FRONT_PAGE_SOURCES = [SITE / "src" / "pages" / "index.tsx", *sorted((SITE / "src" / "components").rglob("*.tsx"))]


def _install_commands() -> list[str]:
    data = json.loads(INSTALL_STEPS.read_text(encoding="utf-8"))
    return [command for group in data["groups"] for step in group for command in step["run"]]


def _missing_in_order(text: str, commands: list[str]) -> list[str]:
    """Commands that do not appear in ``text`` in the given order."""
    missing, cursor = [], 0
    for command in commands:
        found = text.find(command, cursor)
        if found == -1:
            missing.append(command)
        else:
            cursor = found + len(command)
    return missing


def test_install_sequence_wires_hooks_and_the_authoring_skill():
    commands = _install_commands()
    assert "scar hook install" in commands
    assert "scar skill install" in commands


def test_readme_and_quickstart_follow_the_install_sequence():
    commands = _install_commands()
    for path in (ROOT / "README.md", SITE / "docs" / "quickstart.md"):
        missing = _missing_in_order(path.read_text(encoding="utf-8"), commands)
        assert not missing, (
            f"{path.relative_to(ROOT)} lacks, or reorders, install steps {missing}; "
            "website/src/data/install-steps.json is the sequence"
        )


def test_front_page_renders_the_install_sequence_from_the_data_file():
    sources = "\n".join(p.read_text(encoding="utf-8") for p in FRONT_PAGE_SOURCES if p.is_file())
    assert "@site/src/data/install-steps.json" in sources
    for command in _install_commands():
        assert command not in sources, f"front page hard-codes {command!r}; render it from the data file"


# --- #469: the front page shows real scars -----------------------------------

FRONT_PAGE_DATA = SITE / "src" / "data" / "front-page.json"
SCARS = ROOT / ".scars"


def _front_page() -> dict:
    return json.loads(FRONT_PAGE_DATA.read_text(encoding="utf-8"))


def _scar_file(scar_id: int) -> Path:
    found = sorted(SCARS.glob(f"{scar_id:04d}-*.md"))
    assert len(found) == 1, f"expected one active file for scar {scar_id}, found {found}"
    return found[0]


def _anchor_lines(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index("anchors:") + 1
    anchors = []
    for line in lines[start:]:
        if not line.startswith("  - "):
            break
        anchors.append(line)
    return anchors


def test_front_page_scars_are_real_and_active():
    from scar.store import read_scar

    data = _front_page()
    for entry in [data["featured"], *data["types"]]:
        scar = read_scar(_scar_file(entry["id"]))
        assert scar.status == "active", f"scar {entry['id']} is {scar.status}; pick an active one"
        if "type" in entry:
            assert scar.type == entry["type"], f"scar {entry['id']} is a {scar.type}"
            assert entry["highlight"] < len(_anchor_lines(_scar_file(entry["id"])))
    assert [t["type"] for t in data["types"]] == ["deadend", "fence", "landmine"]


def test_front_page_scars_show_no_em_dash():
    """The page shows the featured scar's whole file (minus authors:) and the
    other scars' titles, so those are public copy too."""
    data = _front_page()
    shown = [_scar_file(data["featured"]["id"]).read_text(encoding="utf-8")]
    shown += [read_title(_scar_file(t["id"])) for t in data["types"]]
    assert not [s for s in shown if EM_DASH in s]


def read_title(path: Path) -> str:
    from scar.store import read_scar

    return read_scar(path).title


def test_front_page_demo_edit_is_the_one_its_scar_forbids():
    """The hero shows an illustrative edit the featured scar warns against.
    It has to apply to the real source and trip the scar's real tripwire, or
    the page demonstrates something Scar would not do."""
    from scar.store import read_scar

    featured = _front_page()["featured"]
    scar = read_scar(_scar_file(featured["id"]))
    assert scar.symbol_anchors, "the featured scar needs a symbol anchor to point the editor at"
    source_path, symbol = scar.symbol_anchors[0].split("::", 1)
    source = (ROOT / source_path).read_text(encoding="utf-8")
    assert re.search(rf"(?m)^(def|class) {re.escape(symbol)}\b", source), symbol
    edit = featured["edit"]
    lines = [line for line in source.splitlines() if edit["from"] in line]
    assert len(lines) == 1, f"{edit['from']!r} must name exactly one line of {source_path}"
    violation = re.compile(scar.violation)
    assert not violation.search(lines[0])
    assert violation.search(lines[0].replace(edit["from"], edit["to"]))


def test_front_page_is_generated_from_the_scar_files():
    package = json.loads((SITE / "package.json").read_text(encoding="utf-8"))
    assert "sync-front-page.mjs" in package["scripts"]["sync"]
    sources = "\n".join(p.read_text(encoding="utf-8") for p in FRONT_PAGE_SOURCES if p.is_file())
    assert "@site/src/generated/front-page.json" in sources
    ignored = (SITE / ".gitignore").read_text(encoding="utf-8")
    assert "src/generated/" in ignored


def test_docs_deploy_runs_when_the_shown_files_change():
    """The front page reads .scars/ and the featured scar's source file, so a
    change to either has to redeploy the site."""
    from fnmatch import fnmatch

    from scar.store import read_scar

    workflow = (ROOT / ".github" / "workflows" / "docs.yml").read_text(encoding="utf-8")
    m = re.search(r"push:\n(?:.*\n)*?\s+paths: \[([^\]]*)\]", workflow)
    assert m, "docs.yml push trigger has no paths filter"
    paths = [p.strip().strip("'\"") for p in m.group(1).split(",")]
    featured = read_scar(_scar_file(_front_page()["featured"]["id"]))
    shown = [_scar_file(_front_page()["featured"]["id"]), ROOT / featured.symbol_anchors[0].split("::")[0]]
    for path in shown:
        rel = path.relative_to(ROOT).as_posix()
        assert any(fnmatch(rel, p) for p in paths), f"docs.yml does not redeploy on {rel}"
    assert workflow.count(m.group(1)) == 2, "push and pull_request must watch the same paths"


# --- #469: docs live under /docs ---------------------------------------------


def _doc_slugs() -> set[str]:
    return {p.stem for p in (SITE / "docs").glob("*.md") if p.stem != "index"} | {"changelog"}


def test_docs_move_off_the_site_root():
    text = _config_text()
    assert "routeBasePath: 'docs'" in text
    assert (SITE / "src" / "pages" / "index.tsx").is_file()


def test_old_doc_urls_redirect():
    package = json.loads((SITE / "package.json").read_text(encoding="utf-8"))
    assert "@docusaurus/plugin-client-redirects" in package["dependencies"]
    assert "@docusaurus/plugin-client-redirects" in _config_text()


def test_links_into_the_docs_use_the_docs_path():
    pattern = re.compile(r"daily-nerd\.github\.io/Scar/([a-z-]+)")
    for path in (ROOT / "README.md", STATIC / "llms.txt", SITE_CONFIG):
        for slug in pattern.findall(path.read_text(encoding="utf-8")):
            assert slug not in _doc_slugs(), f"{path.name} links /Scar/{slug}; it moved to /Scar/docs/{slug}"


# --- #469: self-hosted type ---------------------------------------------------


def test_site_fonts_are_self_hosted_with_their_licences():
    css = (SITE / "src" / "css" / "custom.css").read_text(encoding="utf-8")
    faces = re.findall(r"@font-face\s*\{([^}]*)\}", css)
    families = {re.search(r"font-family:\s*'([^']+)'", f).group(1) for f in faces}
    assert {"Hanken Grotesk", "JetBrains Mono"} <= families
    for face in faces:
        for url in re.findall(r"url\('?([^)']+)'?\)", face):
            assert not url.startswith("http"), f"font loaded from a third party: {url}"
            font = STATIC / url.lstrip("/")
            assert font.is_file(), url
            assert (font.parent / "OFL.txt").is_file(), f"{url} ships without its licence"


# --- #469: README wordmark ----------------------------------------------------


def test_readme_opens_with_the_wordmark_for_both_themes():
    """PyPI renders the README too and needs absolute image URLs; it drops
    <source>, so the <img> fallback is the light-theme (ink) mark."""
    head = (ROOT / "README.md").read_text(encoding="utf-8").split("\n## ", 1)[0]
    assert "<picture>" in head
    dark = re.search(r'<source media="\(prefers-color-scheme: dark\)" srcset="([^"]+)"', head)
    light = re.search(r'<img [^>]*src="([^"]+)"', head)
    assert dark and light, "README header needs a dark <source> and an <img> fallback"
    raw = "https://raw.githubusercontent.com/Daily-Nerd/Scar/main/"
    for url, mark in ((dark.group(1), "scar-wordmark-scar.svg"), (light.group(1), "scar-wordmark-ink.svg")):
        assert url.startswith(raw), url
        assert url.endswith(mark), url
        assert (ROOT / url[len(raw):]).is_file(), url


# --- #471: one name, one tagline ---------------------------------------------
#
# The name in running text is "Scar" (not SCAR, not scar); the tagline is a
# single sentence. Both were hand-copied and drifted. The site derives the
# tagline from docusaurus.config.ts; the README cannot import, so it is pinned.

TAGLINE = "Pin what went wrong to the code it went wrong in."
SITE_CONFIG = SITE / "docusaurus.config.ts"
# The upper-case file name is a real file in the repo, not the product name.
NAME_ALLOWED = ("SCAR-FORMAT",)


def test_public_copy_never_spells_the_name_in_capitals():
    offenders = []
    for path in [*_house_style_copy(), SITE_CONFIG]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            scrubbed = line
            for allowed in NAME_ALLOWED:
                scrubbed = scrubbed.replace(allowed, "")
            if re.search(r"\bSCAR\b", scrubbed):
                offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert not offenders, 'write "Scar", not "SCAR":\n' + "\n".join(offenders)


def test_site_title_is_the_name():
    assert re.search(r"^\s*title:\s*'Scar',", SITE_CONFIG.read_text(encoding="utf-8"), re.M)


def test_tagline_is_the_approved_sentence_everywhere():
    config = SITE_CONFIG.read_text(encoding="utf-8")
    assert f"tagline: '{TAGLINE}'" in config
    assert TAGLINE in (ROOT / "README.md").read_text(encoding="utf-8")
    assert TAGLINE in (STATIC / "llms.txt").read_text(encoding="utf-8")


def test_front_page_reads_the_tagline_from_the_site_config():
    for name in ("pages/index.tsx", "components/FrontPage/Hero.tsx"):
        source = (SITE / "src" / name).read_text(encoding="utf-8")
        assert "siteConfig.tagline" in source, name
        assert TAGLINE not in source, f"{name} hand-copies the tagline"


# --- #477: relative links in the root docs resolve ----------------------------

LINKED_DOCS = ["README.md", "AGENTS.md", "CONTRIBUTING.md", "SPEC.md", "SCAR-FORMAT.md"]
MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def test_relative_links_in_root_docs_resolve():
    broken = []
    for name in LINKED_DOCS:
        text = (ROOT / name).read_text(encoding="utf-8")
        in_fence = False
        for number, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
            if in_fence:
                continue
            for target in MD_LINK.findall(line):
                if re.match(r"^([a-z][a-z0-9+.-]*:|#|/)", target):
                    continue
                path = target.split("#", 1)[0]
                if path and not (ROOT / name).parent.joinpath(path).exists():
                    broken.append(f"{name}:{number}: {target}")
    assert not broken, "broken relative links:\n" + "\n".join(broken)


def test_reusable_workflow_installs_the_symbols_extra_once_by_default():
    """#492: the extra is part of the install, chosen once, in the install
    script (#520). symbols: false opts out and tells lint to accept unchecked
    anchors."""
    inputs = _workflow_inputs()
    assert inputs["symbols"]["type"] == "boolean"
    assert inputs["symbols"]["default"] == "true"
    text = WORKFLOW.read_text(encoding="utf-8")
    script = (ROOT / ".github" / "scripts" / "install-scar.sh").read_text(encoding="utf-8")
    assert script.count("--extra symbols") == 1, "the extra is chosen once"
    assert "--extra" not in text
    assert "--allow-unchecked-symbols" in text




def _job_section(name: str) -> str:
    text = WORKFLOW.read_text(encoding="utf-8")
    jobs = text.split("\njobs:\n", 1)[1]
    sections = re.split(r"(?m)^  (?=[a-z][a-z-]*:\n)", jobs)[1:]
    return {s.split(":", 1)[0]: s for s in sections}[name]


def test_check_diff_input_is_one_three_valued_string_off_by_default():
    """#521: one input, off | warn | fail. Two booleans would allow the
    meaningless 'fail but do not check' pair."""
    spec = _workflow_inputs()["check-diff"]
    assert spec["type"] == "string"
    assert spec["default"] == "off"
    assert "check-diff-fail" not in _workflow_inputs()
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "off, warn or fail" in text, "the ::error:: must name the allowed values"


def test_check_diff_job_contract():
    job = _job_section("diff-check")
    assert "name: scar diff check" in job
    assert "needs: source" in job
    assert "SCAR_FROM" not in job
    assert "runs-on: ${{ fromJSON(inputs.runs-on) }}" in job
    assert "contents: read" in job
    assert "issues: write" not in job and "pull-requests: write" not in job
    # Runs unless off, so a typo is rejected instead of silently passing.
    assert "inputs.check-diff != 'off'" in job
    # The event and the PR SHAs reach the shell through env:, never run:.
    assert "github.event.pull_request.base.sha" in job
    assert "github.event.pull_request.head.sha" in job
    assert "pull_request_target" in job
    assert "$GITHUB_STEP_SUMMARY" in job
    assert "--fail-violations" in job
    # The guard runs first and gates every install step, so a bad value or a
    # non-PR event fails or skips before anything is fetched.
    assert job.index("id: guard") < job.index("actions/checkout") < job.index("Install scar (hash-verified)")
    assert job.count("if: ${{ steps.guard.outputs.active == 'true' }}") >= 4
    assert "check --diff" in job
    assert "--exit-code" not in job, "fail mode gates on violations only"
    # Fails only in fail mode.
    assert '"$CHECK_DIFF" = "fail"' in job
    assert "\u2014" not in job


def test_check_diff_never_runs_on_a_non_pr_event_and_reads_only_the_base_store():
    job = _job_section("diff-check")
    assert "EVENT_NAME: ${{ github.event_name }}" in job
    assert "steps.guard.outputs.active == 'true'" in job
    # Under pull_request_target the default checkout is the base branch, which
    # is what must supply the scars: a PR must not be able to disarm them.
    assert "ref:" not in job.split("actions/checkout", 1)[1].split("- uses: astral", 1)[0]


# --- #528: amendments are documented where a reader looks ---------------------

AMENDMENT_DOCS = {
    "SPEC.md": ["scar amend", "amends_base", "not authentication", "--yes", "older"],
    "README.md": ["scar amend", "--yes"],
    "website/docs/agents.md": ["scar amend", "amends_base", "amendment pending", "older"],
    "AGENTS.md": ["scar amend"],
    "src/scar/skills/scar-authoring/SKILL.md": ["scar amend"],
}


@pytest.mark.parametrize("name", sorted(AMENDMENT_DOCS))
def test_amendment_documented(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    missing = [needle for needle in AMENDMENT_DOCS[name] if needle not in text]
    assert not missing, f"{name} does not mention: {missing}"


def test_website_does_not_say_the_act_is_kept_under_an_org():
    """Under an org the same write signs the amended record, so the act is
    renewed. The website said it was kept, which is true only without an org."""
    text = (ROOT / "website/docs/agents.md").read_text(encoding="utf-8")
    sentence = next(line for line in text.splitlines() if "scar amend <id>" in line)
    assert "the act and the existing evidence are kept" not in sentence
    assert "renewed" in sentence


def test_spec_documents_what_scar_query_returns_for_amendments():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    line = next(ln for ln in spec.splitlines() if ln.startswith("`scar mcp` exposes"))
    assert "each match also carries `amends` and `amends_base`" in line


def test_spec_documents_the_amends_values_it_refuses():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    assert '`amends: "3"`' in spec          # a quoted number is not a number
    assert "more than once" in spec         # a duplicate key is ambiguous
    assert "archived amendment" in spec     # history, never judged


def test_review_queue_comment_names_the_candidate_file_name():
    src = (ROOT / "src/scar/cli.py").read_text(encoding="utf-8")
    block = src.split("# An amendment shows on the row of the scar it would change", 1)[1][:400]
    assert "nothing the candidate says reaches the issue" not in block


def test_spec_names_the_amendment_sections():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    assert "### 5.1 Amending an active scar" in spec
    assert "### 10.17 The amendment base" in spec
    # the base fingerprint guards against accident, and says so
    assert "accident, not forgery" in spec


def test_amendment_docs_carry_no_attribution_or_session_link():
    pattern = re.compile(r"generated with|claude\.ai/code/session", re.IGNORECASE)
    hits = [
        f"{name}: {m.group(0)}"
        for name in AMENDMENT_DOCS
        for m in pattern.finditer((ROOT / name).read_text(encoding="utf-8"))
    ]
    assert not hits, hits


def test_amendment_docs_say_what_the_code_does():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    agents = (ROOT / "website" / "docs" / "agents.md").read_text(encoding="utf-8")
    record = (ROOT / "src" / "scar" / "record.py").read_text(encoding="utf-8")
    # 10.17: the diff is the file's own bytes against the bytes to be written
    sec = spec[spec.index("### 10.17 The amendment base"):]
    sec = sec[:sec.index("\n### ", 10)] if "\n### " in sec[10:] else sec
    assert "re-serialized" not in sec and "reserialized" not in sec
    assert "bytes" in sec and "printable" in sec.lower()
    doc = record[record.index("def amendment_diff"):]
    assert "reserialized" not in doc.split('"""')[1]
    # 4.2: the empty values are null and "", not "empty"
    assert "empty on active scars" not in spec
    assert "`amends` is `null` and `amends_base` is `\"\"` on active scars" in spec
    # apply_amendment appends every non-note entry
    assert "url/commit/issue/" not in record
    # agents.md names the no-org signed refusal of 10.8
    assert "Without an org the existing act is left as it is" not in agents
    assert "would change its record" in agents


def test_docs_say_amendments_have_their_own_status_and_old_clis_refuse_them():
    """Version skew (#528): the control is the status, not a pinned version, so
    no document may tell people an older CLI promotes an amendment."""
    texts = {n: (ROOT / n).read_text(encoding="utf-8")
             for n in ("SPEC.md", "README.md", "AGENTS.md", "website/docs/agents.md",
                       "src/scar/skills/scar-authoring/SKILL.md")}
    for name, text in texts.items():
        assert "status: amendment" in text, name
        assert "as a new, duplicate scar" not in text, name
        assert "promotes such a candidate as a duplicate" not in text, name
        assert "so pin `scar-version` to a release" not in text, name
    for name in ("SPEC.md", "README.md", "website/docs/agents.md"):
        assert "refuses" in texts[name] and "older" in texts[name], name


# --- #532: the frontmatter read contract is documented where a reader looks ---

READ_CONTRACT_DOCS = {
    "SPEC.md": [
        "### Reading the frontmatter",
        "absent key",
        "present but unreadable",
        "indented deeper than the key",
        "first continuation line",
        "quoted-empty",
        "comment-only",
        "malformed number",
        "READ_RULES",
        "`id`, `type`, `title`, `severity`, `promoted_from`",
        "fails closed",
        "`confidence`",
        "Nothing was written",
        "listed as broken",
        "Two readings",
        "dash alone",
        "exact inverse",
        "reads back as the same value",
    ],
    "SCAR-FORMAT.md": [
        "present but unreadable",
        "indented deeper than the key",
        "never read as the line below it",
        "listed as broken",
        "refuse to write",
        "two readings",
    ],
    "website/docs/agents.md": [
        "present but unreadable",
        "scar lint",
        "listed as broken",
        "two readings",
    ],
}


@pytest.mark.parametrize("name", sorted(READ_CONTRACT_DOCS))
def test_read_contract_documented(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    missing = [needle for needle in READ_CONTRACT_DOCS[name] if needle not in text]
    assert not missing, f"{name} does not mention: {missing}"


def test_spec_names_every_blocking_field():
    """The blocking set in the docs is the one READ_RULES enforces, not a copy
    that can drift."""
    from scar.model import READ_RULES

    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = spec.split("### Reading the frontmatter", 1)[1].split("### Type semantics", 1)[0]
    blocking = [n for n, r in READ_RULES.items() if r.blocks_firing]
    missing = [n for n in blocking if f"`{n}`" not in section
               and n.replace("_anchors", "") not in section]
    assert not missing, f"SPEC read contract does not name blocking fields: {missing}"


# --- #532 review round: the docs say only what the code does ---

def _read_section(name, start, end=None):
    text = (ROOT / name).read_text(encoding="utf-8")
    section = text.split(start, 1)[1]
    return section.split(end, 1)[0] if end else section


def test_read_contract_docs_name_only_commands_that_exist():
    """`append-note` is not a command and `reanchor` writes with `--apply`; a
    doc naming either sends a reader to a command that does not exist."""
    for name in ("SPEC.md", "SCAR-FORMAT.md", "website/docs/agents.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "append-note" not in text, name
        assert "reanchor --write" not in text, name
    spec = _read_section("SPEC.md", "### Reading the frontmatter", "### Type semantics")
    assert "`reanchor --apply`" in spec


def test_spec_states_the_one_firing_rule_with_its_exception():
    """No claim that no command reads the status alone: the amend eligibility
    checks do, by design (a challenged scar can be amended, a blocked one is
    refused by the writer)."""
    spec = _read_section("SPEC.md", "### Reading the frontmatter", "### Type semantics")
    assert "no command decides it from the status alone" not in spec
    assert "amend" in spec.split("One function decides firing", 1)[1].split("**The writer", 1)[0]


def test_spec_states_the_shapes_the_review_round_pinned():
    spec = _read_section("SPEC.md", "### Reading the frontmatter", "### Type semantics")
    for needle in (
        "dash on its own line",           # B1
        "starts with `#` is data",        # I4
        "only blanks",                    # M1
        "the text of its own line",       # I6, promotion_act
        "`scar amend` refuses",           # I1
    ):
        assert needle in spec, needle


def test_other_docs_state_the_review_round_shapes():
    fmt = (ROOT / "SCAR-FORMAT.md").read_text(encoding="utf-8")
    assert "starts with `#` is data" in fmt
    assert "dash on its own line" in fmt
    agents = _read_section("website/docs/agents.md", "## Unreadable values", "## Trust model")
    assert "`scar amend` refuses" in agents
    assert "starts with `#` is data" in agents


def test_record_py_comment_does_not_promise_a_repair_amend_refuses():
    text = (ROOT / "src" / "scar" / "record.py").read_text(encoding="utf-8")
    assert "so an amendment can repair one" not in text
    assert "`scar amend` refuses" in text


# --- #535: --root pins the store, check --overlap answers a directory query ---

def _spec_section_9_14() -> str:
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    assert "### 9.14 " in spec
    return spec.split("### 9.14 ", 1)[1].split("\n## ", 1)[0]


def test_spec_documents_root_pinning():
    sec = _spec_section_9_14()
    assert "scar --root DIR <command>" in sec
    for needle in ("never searches", "outside --root", "exit 2", "scar --help",
                   "init", "harvest", "draft-check", "--repo", "--all-repos"):
        assert needle in sec, needle


def test_spec_documents_the_root_refusals():
    sec = _spec_section_9_14()
    for needle in ("empty", "unknown `~user`", "NUL", "given more than once",
                   "store directory", "symlink", "case-insensitive",
                   "existing behavior", "cannot be resolved"):
        assert needle in sec, needle


def test_spec_documents_overlap():
    sec = _spec_section_9_14()
    for needle in ("check --overlap", "scar check --help", "path anchors",
                   "--diff", "--top-k", "challenged", "srcx/a.py"):
        assert needle in sec, needle


def test_spec_documents_prefix_boundary_as_existing_behavior():
    sec = _spec_section_9_14()
    assert "no `/` boundary" in sec and "existing behavior" in sec


def test_readme_and_quickstart_show_root_and_overlap():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    quick = (SITE / "docs" / "quickstart.md").read_text(encoding="utf-8")
    assert "scar --root DIR" in readme and "--overlap" in readme
    assert "scar check src/auth/ --overlap" in quick


def test_root_and_overlap_docs_have_no_em_dash_or_attribution():
    for path in (ROOT / "SPEC.md", ROOT / "README.md", SITE / "docs" / "quickstart.md"):
        text = _spec_section_9_14() if path.name == "SPEC.md" else path.read_text(encoding="utf-8")
        assert "\u2014" not in text, path


# --- #538: Scar's state has its own name, the bytes have not moved ------------


def _text(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def _agents_state_section():
    text = _text("website", "docs", "agents.md")
    assert "## Where Scar keeps its state" in text
    return text.split("## Where Scar keeps its state", 1)[1].split("\n## ", 1)[0]


def test_the_state_link_is_documented_where_users_look():
    agents = _agents_state_section()
    for needle in ("~/.scar/state", "~/.claude/scar-state", "SCAR_STATE_DIR",
                   "symlink", "older"):
        assert needle in agents, needle
    spec = _text("SPEC.md")
    for needle in ("~/.scar/state", "~/.claude/scar-state", "SCAR_STATE_DIR", "symlink"):
        assert needle in spec, needle


def test_the_docs_name_every_case_where_scar_writes_to_the_old_folder_directly():
    agents = _agents_state_section()
    for needle in ("a file", "real folder", "somewhere else", "symlinks"):
        assert needle in agents, needle


def test_the_state_docs_do_not_overclaim_a_move_that_did_not_happen():
    for text in (_text("SPEC.md"), _agents_state_section()):
        assert "Nothing is copied" not in text
        assert "no firing is lost" not in text
        assert "Before 0.41" not in text
        assert "renames that folder" not in text


def test_the_ci_comment_and_source_docstrings_name_the_new_path():
    assert "real ~/.scar/state firing log" in _text(".github", "workflows", "ci.yml")
    stale = [str(p.relative_to(ROOT)) for p in sorted((ROOT / "src").rglob("*.py"))
             if p.name != "state.py" and "claude/scar-state" in p.read_text(encoding="utf-8")]
    assert stale == []


def test_the_state_docs_warn_with_the_link_name_and_say_how_to_remove_it():
    for text in (_text("SPEC.md"), _agents_state_section()):
        assert "rm -rf ~/.claude/scar-state/" not in text
    agents = _agents_state_section()
    assert "rm -rf ~/.scar/state/" in agents
    assert "rm ~/.scar/state" in agents
    assert "no trailing slash" in agents or "without a trailing slash" in agents


def test_the_state_docs_describe_the_fresh_machine_rule():
    agents = _agents_state_section()
    for needle in ("~/.claude does not exist", "real folder", "older"):
        assert needle in agents, needle
    assert "never creates" in agents
    spec = _text("SPEC.md")
    assert "~/.claude does not exist" in spec


def test_the_state_docs_say_what_happens_in_every_fallback_without_a_claude_folder():
    agents = _agents_state_section()
    for needle in ("no state is written", "stay silent", "every human command",
                   "never creates ~/.claude"):
        assert needle in agents, needle
    spec = _text("SPEC.md")
    assert "writes no state" in spec and "never creates `~/.claude`" in spec


def test_the_state_docs_say_an_empty_override_is_unset_and_count_entries_not_rows():
    agents = _agents_state_section()
    assert "empty `SCAR_STATE_DIR` is treated as unset" in agents
    assert "entries" in agents and "reports the rows" not in agents


# --- #536: candidate activity is documented where consumers look -------------

def test_spec_documents_candidate_activity_contract():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    for needle in ("candidate_activity", "candidate_activity_over_threshold",
                   "`not_measured`", '"no_state"', "candidate_review_after_matches",
                   "candidate-activity.jsonl", "dropped_candidate_rows",
                   "shared-matcher matches on every runtime",
                   "Windsurf logs only blocks", "empty in CI"):
        assert needle in spec, needle
    assert "would have fired" not in spec
    assert "candidate_review_after_firings" not in spec


def test_agents_doc_lists_the_candidate_activity_state_file():
    text = (ROOT / "website" / "docs" / "agents.md").read_text(encoding="utf-8")
    assert "candidate-activity.jsonl" in text
    assert "never shown to an agent" in text


# --- #547: the session key is documented where the row fields are -------------

def test_spec_documents_the_session_key_contract():
    from scar.hooks import NO_SESSION_BUCKET, SESSION_KEY_DOMAIN, SESSION_KEY_KEY
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = " ".join(spec.split("### 9.6 ", 1)[1].split("\n### ", 1)[0].split())
    assert f"`{SESSION_KEY_KEY}`" in section
    # The preimage prefix is a published contract: a consumer recomputes the key
    # from it, so the doc must name the one the code uses.
    assert SESSION_KEY_DOMAIN.rstrip(b"\0").decode() in section
    for needle in ("no secret salt", "is listed in `absent_keys`", "trajectory_id"):
        assert needle in section, f"SPEC 9.6 does not say: {needle}"
    # The promise is about Scar's state, not one file: Windsurf's block-once
    # memory and the stop drafter's marker and log used to keep the raw id.
    assert "never written to Scar's state" in section
    assert "never written to the firing log" not in section
    assert NO_SESSION_BUCKET in section
    # Old raw-named data is removed by each file's owner, not left to age out.
    assert "stay on disk until they age out" not in section
    from scar.hooks import DRAFTER_MIGRATED, SESSION_FORMAT
    for needle in ("block-once", "stop drafter", "removes", DRAFTER_MIGRATED,
                   f"drafted-{SESSION_FORMAT}-", f"`{SESSION_FORMAT}:",
                   "format version", "a newer scar", "authorship prompt",
                   "two stats"):
        assert needle in section, f"SPEC 9.6 does not say: {needle}"
    # The Windsurf sentence used to say its rows list both keys and stop there.
    windsurf = section.split("Windsurf's payload carries", 1)[1].split("Those rows", 1)[0]
    assert "`session_key`" in windsurf


# --- #550: the near_miss config key is documented where consumers look -------

def test_spec_documents_the_near_miss_config_key():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = spec[spec.index("### 10.6 Config"):spec.index("### 10.7 ")]
    for needle in ("`near_miss`", "`scars`", "opt-in", "capture is off",
                   "never fails the load", "`scar lint` reports"):
        assert needle in section, needle


def test_spec_documents_the_near_miss_file():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    assert "`near-miss.jsonl`" in spec[spec.index("Unsupported surfaces"):spec.index("Where machine state lives")]
    section = spec[spec.index("### 9.15 "):spec.index("### 9.16 ")]
    for needle in ("near-miss.jsonl", "kind: near_miss", "session_key", "scar_id", "grade",
                   "area_check", "echo", "seconds_since_firing", "firing_arm",
                   "command_class", "path_overlap_count", "absent_keys",
                   "no command text", "no hash of one", "Nothing in Scar reads it",
                   "closed set"):
        assert needle in section, needle


def test_near_miss_window_and_check_classes_match_the_hook():
    from scar import firing_log, hooks, near_miss
    from scar.match import MAX_ANCHOR_SCAN
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = spec[spec.index("### 9.15 "):spec.index("### 9.16 ")]
    for needle in (f"{near_miss.WINDOW_SECONDS // 60} minutes",
                   f"{hooks.NEAR_MISS_TAIL_LINES} lines", "same session", "scar_ids",
                   "Claude Code", "Codex", "Bash", "first simple command",
                   "git grep", "sed -n", "scar inject", "scar lint", f"{MAX_ANCHOR_SCAN:,} characters",
                   *firing_log.NEAR_MISS_GRADES, *firing_log.NEAR_MISS_COMMAND_CLASSES):
        assert needle in section, needle


def test_spec_documents_origin_at_write_time_and_in_stats():
    from scar.firing_log import VIOLATION_ORIGIN_VERSION
    from scar.match import MAX_ANCHOR_SCAN, ORIGIN_SOURCE
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = " ".join(spec[spec.index("### 9.16 "):spec.index("### 9.17 ")].split())
    for needle in ("`violation_origin`", "`{}`", "`armed_ids`", "old_string",
                   f"`violation_origin_version: {VIOLATION_ORIGIN_VERSION}`",
                   f"{MAX_ANCHOR_SCAN:,} characters", "SHA-256", "in memory",
                   "introduced", "inherited", "unknown", "unjoined",
                   "`edit_id`", "`session_key`", "`target`", "`runtime`",
                   "`violation_origin.per_scar`", "`per_scar: []`", "`compliance.V`",
                   *ORIGIN_SOURCE):
        assert needle in section, needle


def test_spec_documents_holdout_assignment_visibility_and_reporting():
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = " ".join(spec[spec.index("### 9.17 "):spec.index("## 10. Signed promotion")].split())
    for field in ("experiments.holdout", "scar-holdout-v1", "session_key", "scar_id",
                  "2**64", "treated", "held_out", "unassigned", "armed", "armed_ids",
                  "holdout.active", "holdout.per_scar", "arm_unknown", "prereg_sha256",
                  "prereg_ok", "--prereg-file", "unverified", "injection_rate",
                  "compliance.F", "retrieval_misses", "Windsurf", "manual"):
        assert field in section, field
    config = spec[spec.index("### 10.6 Config"):spec.index("### 10.7 ")]
    for name in ("experiments.holdout", "share", "assign", "enabled", "prereg_sha256"):
        assert name in config


def test_documented_study_parses_and_is_disabled(tmp_path):
    from scar import config
    agents = (ROOT / "website/docs/agents.md").read_text(encoding="utf-8")
    section = agents.split("## Optional reminder study", 1)[1].split("\n## ", 1)[0]
    example = section.split("```json\n", 1)[1].split("```", 1)[0]
    (tmp_path / config.CONFIG_NAME).write_text(example, encoding="utf-8")
    cfg = config.load(tmp_path)
    assert not cfg.problems and not cfg.observed_scar_ids()
    (study,) = cfg.holdout
    assert study.enabled is False
    for name in ("experiments.holdout", "Windsurf", "post-action", "scar lint",
                 "near-miss.jsonl", "scar stats --json", "holdout", "firing_arm"):
        assert name in section
    methodology = (ROOT / "website/docs/methodology.md").read_text(encoding="utf-8")
    for name in ("holdout.active", "holdout.per_scar", "--prereg-file", "prereg_ok",
                 "arm_unknown", "compliance.F", "unassigned", "retrieval_misses"):
        assert name in methodology
