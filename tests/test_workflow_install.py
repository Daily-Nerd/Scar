"""#520: the reusable workflow installs scar and every dependency from a lock,
verified against hashes, so a compromised transitive release on PyPI cannot
enter a caller's CI.

The install is owned by .github/scripts/install-scar.sh. The workflow only
chooses the source tree (the checkout, or Scar cloned at the release tag that
scar-version names) and hands it to the script. These tests hold two things:
the shape of the workflow (pinned uv, pinned actions, one identical install
step per job, no unlocked path back in), and the script's behavior against a
stand-in uv, so no network is needed and a refusal can be provoked on demand.
"""

import os
import re
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "scar.yml"
SCRIPT = ROOT / ".github" / "scripts" / "install-scar.sh"
ACTION = ROOT / "action.yml"

INSTALL_STEP = "Install scar (hash-verified)"


def _jobs() -> dict[str, str]:
    text = WORKFLOW.read_text(encoding="utf-8")
    jobs = text.split("\njobs:\n", 1)[1]
    sections = re.split(r"(?m)^  (?=[a-z][a-z-]*:\n)", jobs)[1:]
    return {s.split(":", 1)[0]: s for s in sections}


def _step(section: str, name: str) -> str:
    """The text of the step called ``name``, up to the next step."""
    marker = f"      - name: {name}\n"
    assert marker in section, f"no step {name!r}"
    rest = section.split(marker, 1)[1]
    return marker + re.split(r"(?m)^      - ", rest, maxsplit=1)[0]


def _setup_uv(section: str) -> str:
    match = re.search(r"(?ms)^      - uses: astral-sh/setup-uv@.*?(?=^      - |\Z)", section)
    assert match, "job has no setup-uv step"
    return match.group(0)


def _ungated(step: str) -> str:
    """The step without a step-level ``if:``. The diff-check job installs only
    on a pull request event, so its three install steps carry one gating line
    the other jobs do not; everything else must still match byte for byte."""
    return re.sub(r"(?m)^        if: .*\n", "", step)


def _scar_jobs() -> dict[str, str]:
    return {n: s for n, s in _jobs().items() if n != "source"}


def test_every_job_that_runs_scar_has_the_same_install_step():
    jobs = _scar_jobs()
    assert len(jobs) >= 2, "expected the lint and review-queue jobs"
    steps = {n: _ungated(_step(s, INSTALL_STEP)) for n, s in jobs.items()}
    assert len(set(steps.values())) == 1, "the install step drifted between jobs"
    setups = {n: _ungated(_setup_uv(s)) for n, s in jobs.items()}
    assert len(set(setups.values())) == 1, "the setup-uv step drifted between jobs"
    for name, section in jobs.items():
        assert "needs: source" in section, name
        order = [section.index("actions/checkout"), section.index("setup-uv"), section.index(INSTALL_STEP)]
        assert order == sorted(order), f"{name}: checkout, then setup-uv, then install"


def test_scar_runs_from_the_verified_environment_only():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "uvx" not in text, "uvx resolves fresh from PyPI with no hash check"
    assert "pip install scar-cli" not in text
    assert "SCAR_FROM" not in text
    for name, section in _scar_jobs().items():
        assert re.search(r"(?m)^\s+(?:run: )?(?:.*\s)?scar (?:lint|sweep|check)", section), name


def test_uv_is_pinned_with_a_verified_checksum():
    for name, section in _scar_jobs().items():
        setup = _setup_uv(section)
        assert re.search(r'version: "\d+\.\d+\.\d+"', setup), f"{name}: uv version must be exact"
        assert "require-checksums: true" in setup, name


def test_every_external_action_is_pinned_by_full_sha():
    text = WORKFLOW.read_text(encoding="utf-8")
    uses = re.findall(r"(?m)^\s*- uses: (\S+)", text)
    assert uses, "expected external actions"
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), f"{ref} is not SHA-pinned"


def test_workflow_run_blocks_interpolate_nothing():
    text = WORKFLOW.read_text(encoding="utf-8")
    blocks = re.findall(r"(?ms)^\s+run: \|\n(.*?)(?=^\s+(?:-|[a-z-]+:)\s|\Z)", text)
    assert blocks
    assert not any("${{" in block for block in blocks)


def test_install_inputs_reach_the_shell_through_env_not_run():
    jobs = _scar_jobs()
    step = _step(next(iter(jobs.values())), INSTALL_STEP)
    assert "${{" not in step
    top = WORKFLOW.read_text(encoding="utf-8").split("\njobs:\n", 1)[0]
    for var in ("SCAR_VERSION: ${{ inputs.scar-version }}", "SYMBOLS: ${{ inputs.symbols }}"):
        assert var in top, var


def test_the_release_lock_pins_the_build_backend():
    """The project is built from the locked checkout with build isolation off,
    so hatchling and its dependencies must arrive from the lock, hashed."""
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "hatchling"' in lock
    assert re.search(r'(?s)name = "hatchling".*?sha256:', lock)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'(?m)^build = \["hatchling', pyproject)


# --- action.yml shares the install with the workflow (#525) ------------------


def _action_text() -> str:
    return ACTION.read_text(encoding="utf-8")


def _action_code() -> str:
    """The action without comment-only lines, so prose cannot trip a check."""
    return "\n".join(ln for ln in _action_text().splitlines() if not ln.lstrip().startswith("#"))


def _action_setup_uv() -> str:
    match = re.search(r"(?ms)^    - name: Install uv\n      uses: astral-sh/setup-uv@.*?(?=^    - |^branding:|\Z)", _action_text())
    assert match, "action has no setup-uv step"
    return match.group(0)


def _uses_and_with(step: str) -> tuple[str, list[str]]:
    uses = re.search(r"uses: (\S+ # \S+)", step)
    assert uses, step
    withs = [ln.strip() for ln in step.split("with:", 1)[1].splitlines() if ln.strip()]
    return uses.group(1), withs


def test_action_and_workflow_use_the_same_setup_uv_step():
    """One uv pin for both: they cannot drift apart."""
    action = _uses_and_with(_action_setup_uv())
    for name, section in _scar_jobs().items():
        assert _uses_and_with(_setup_uv(section)) == action, name
    assert 'version: "0.13.12"' in action[1]
    assert "require-checksums: true" in action[1]
    assert "enable-cache: false" in action[1]


def test_action_pins_every_external_action_by_full_sha():
    uses = re.findall(r"(?m)^\s*(?:- )?uses: (\S+)", _action_text())
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), f"{ref} is not SHA-pinned"


def test_action_installs_with_the_script_the_workflow_calls():
    text = _action_code()
    assert "install-scar.sh" in text
    assert "install-scar.sh" in WORKFLOW.read_text(encoding="utf-8")
    # Install logic lives in the script only: no export, no pip, no clone.
    for forbidden in ("uv export", "pip install", "git clone", "--require-hashes", "uvx"):
        assert forbidden not in text, forbidden


def test_action_install_precedes_lint_and_run_blocks_interpolate_nothing():
    text = _action_code()
    assert text.index("install-scar.sh") < text.index("- name: scar lint")
    blocks = re.findall(r"(?ms)^\s+run: \|\n(.*?)(?=^\s+(?:-|[a-z-]+:)\s|^[a-z]+:|\Z)", text)
    assert blocks
    assert not any("${{" in block for block in blocks)
    inline = re.findall(r"(?m)^\s+run: (?!\|)(.*)$", text)
    assert inline and not any("${{" in line for line in inline)


def test_action_probes_the_scar_on_path_for_the_symbols_opt_out():
    text = _action_text()
    assert "scar lint --help" in text
    assert "*--allow-unchecked-symbols*" in text


def test_action_documents_the_version_input_as_a_pin_check():
    text = _action_text()
    assert "pin the action ref" in text


def test_script_version_mismatch_says_to_pin_the_ref(tmp_path):
    done, _, _ = _run(tmp_path, version="9.9.9", pyproject_version="1.2.3")
    assert done.returncode != 0
    assert "::error::" in done.stderr
    assert "pin the ref" in done.stderr.lower()


# --- the script, against a stand-in uv ---------------------------------------

SHIM = """#!/bin/sh
echo "$*" >> "$UV_LOG"
case "$1 $2" in
  "pip install") [ -n "$UV_FAIL_INSTALL" ] && { echo "hash mismatch" >&2; exit 1; } ;;
esac
exit 0
"""


def _run(
    tmp_path: Path,
    *,
    symbols="true",
    version="",
    fail_install=False,
    pyproject_version="1.2.3",
    lock=True,
):
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    if lock:
        (src / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (src / "pyproject.toml").write_text(
        f'[project]\nname = "scar-cli"\nversion = "{pyproject_version}"\n', encoding="utf-8"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    uv = bin_dir / "uv"
    uv.write_text(SHIM, encoding="utf-8")
    uv.chmod(uv.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "uv.log"
    log.write_text("", encoding="utf-8")
    path_file = tmp_path / "github_path"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_PATH": str(path_file),
        "UV_LOG": str(log),
        "SYMBOLS": symbols,
        "SCAR_VERSION": version,
    }
    if fail_install:
        env["UV_FAIL_INSTALL"] = "1"
    done = subprocess.run(
        ["bash", str(SCRIPT), str(src)], env=env, capture_output=True, text=True, check=False
    )
    return done, log.read_text(encoding="utf-8").splitlines(), path_file


def test_script_exports_the_lock_with_hashes_and_installs_requiring_them(tmp_path):
    done, calls, path_file = _run(tmp_path)
    assert done.returncode == 0, done.stderr
    export = next(c for c in calls if c.startswith("export"))
    assert "--locked" in export, "a lock out of step with pyproject must fail"
    assert "--no-emit-project" in export
    assert "--extra symbols" in export
    assert "--group build" in export
    assert "--no-hashes" not in export
    installs = [c for c in calls if c.startswith("pip install")]
    assert any("--require-hashes" in c and "--no-deps" in c for c in installs)
    project = next(c for c in installs if "--no-build-isolation" in c)
    assert "--no-deps" in project and "--no-index" in project
    assert str(tmp_path / "src") in project
    assert str(tmp_path / "scar-venv" / "bin") in path_file.read_text(encoding="utf-8")


def test_script_symbols_false_drops_the_extra(tmp_path):
    done, calls, _ = _run(tmp_path, symbols="false")
    assert done.returncode == 0, done.stderr
    assert "--extra" not in next(c for c in calls if c.startswith("export"))


def test_script_fails_when_an_install_is_refused(tmp_path):
    done, _, path_file = _run(tmp_path, fail_install=True)
    assert done.returncode != 0
    assert not path_file.exists() or path_file.read_text(encoding="utf-8") == "", (
        "a failed install must not put the environment on PATH"
    )


def test_script_refuses_a_checkout_that_is_not_the_requested_release(tmp_path):
    done, calls, _ = _run(tmp_path, version="9.9.9", pyproject_version="1.2.3")
    assert done.returncode != 0
    assert "9.9.9" in done.stderr and "1.2.3" in done.stderr
    assert not any(c.startswith("pip install") for c in calls)


def test_script_refuses_a_source_with_no_lock(tmp_path):
    done, calls, _ = _run(tmp_path, lock=False)
    assert done.returncode != 0
    assert "uv.lock" in done.stderr
    assert calls == [], "nothing may run before the lock is found"


def test_script_accepts_the_matching_release(tmp_path):
    done, _, _ = _run(tmp_path, version="1.2.3", pyproject_version="1.2.3")
    assert done.returncode == 0, done.stderr


def test_script_never_installs_without_hashes():
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    code = [ln for ln in lines if not ln.lstrip().startswith("#")]
    text = "\n".join(code)
    assert text.count("pip install") == 2
    for line in code:
        if "pip install" in line and "--no-build-isolation" not in line:
            assert "--require-hashes" in line
    assert "--no-hashes" not in text
