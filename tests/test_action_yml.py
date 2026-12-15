"""Shape tests for action.yml (#113) — composite GitHub Action.

Same regex-not-PyYAML posture as test_precommit_hooks.py: action.yml is a
small, deliberately flat manifest, so a line-based parser is enough to keep
this stdlib-only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
ACTION_YML = ROOT / "action.yml"


def _release_version() -> str:
    manifest = json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
    return manifest["."]


def _text() -> str:
    return ACTION_YML.read_text(encoding="utf-8")


def test_action_yml_exists():
    assert ACTION_YML.is_file(), "action.yml must exist at repo root"


def test_action_is_composite():
    assert re.search(r"(?m)^\s*using:\s*[\"']?composite[\"']?\s*$", _text())


def test_action_declares_expected_inputs_with_defaults():
    text = _text()
    inputs = re.search(r"(?ms)^inputs:\n(.*?)^(?:runs|outputs|branding):", text)
    assert inputs, "inputs: block not found"
    block = inputs.group(1)

    expected_defaults = {
        "fail-orphans": "'true'",
        "fail-partial-rot": "'false'",
        # version defaults to the release the action ships in (#449), checked
        # against the release manifest in test_docs.py.
        "version": f"'{_release_version()}' # x-release-please-version",
        "symbols": "'true'",
        "args": "''",
    }
    for name, default in expected_defaults.items():
        name_match = re.search(rf"(?m)^\s{{2}}{re.escape(name)}:\s*$", block)
        assert name_match, f"input '{name}' not declared"
        after = block[name_match.end():]
        default_match = re.search(r"(?m)^\s*default:\s*(.+?)\s*$", after)
        assert default_match, f"input '{name}' has no default"
        assert default_match.group(1) == default, (
            f"input '{name}' default {default_match.group(1)!r} != {default!r}")


def test_action_installs_scar_from_its_own_lock_with_the_shared_script():
    """#525: the action installs through the script the workflow uses, from
    its own checkout, and never resolves from an index."""
    text = "\n".join(ln for ln in _text().splitlines() if not ln.lstrip().startswith("#"))
    assert "pip install" not in text
    assert "uvx" not in text, "uvx resolves fresh from PyPI with no hash check"
    assert 'bash "$ACTION_PATH/.github/scripts/install-scar.sh" "$ACTION_PATH"' in text
    assert "ACTION_PATH: ${{ github.action_path }}" in text


def test_action_installs_the_symbols_extra_by_default():
    """#492: without the extra, --fail-orphans refuses a store with symbol
    anchors, so the extra rides the install unless the caller opts out."""
    text = _text()
    assert "inputs.symbols" in text
    assert "SYMBOLS: ${{ inputs.symbols }}" in text
    assert "--allow-unchecked-symbols" in text


def test_action_runs_scar_lint():
    text = _text()
    assert re.search(r"scar lint", text)


def test_action_uses_fail_orphans_input_conditionally():
    text = _text()
    assert "inputs.fail-orphans" in text
    assert "--fail-orphans" in text


def test_action_uses_fail_partial_rot_input_conditionally():
    text = _text()
    assert "inputs.fail-partial-rot" in text
    assert "--fail-partial-rot" in text


def test_action_forwards_extra_args_input():
    text = _text()
    assert "inputs.args" in text
