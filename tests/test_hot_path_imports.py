"""Importing these modules does not import rich (#481).

installer.py is reached from the session-notice hook (precheck_installed) and
also prints for the human `hook` / `skill` commands through scar.output, so
importing scar.output must not import rich: the console is built on first use.
This is a statement about the modules, not about the `scar hook <kind>`
process: that goes through cli.py, which imports rich_argparse, so the process
loads rich anyway (on main too). What it guarantees is that these modules add
no rich import of their own to the hook path.
"""
import subprocess
import sys

import pytest

MODULES = ["scar.output", "scar.installer", "scar.hooks", "scar.cascade", "scar.codex",
           "scar.mcp", "scar.hosts", "scar.record", "scar.actor", "scar.model", "scar.disposition",
           "scar.config", "scar.firing_log", "scar.near_miss", "scar.holdout_stats"]


@pytest.mark.parametrize("module", MODULES)
def test_importing_a_hot_path_module_does_not_import_rich(module):
    code = f"import sys, {module}; sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)"
    proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"importing {module} imported rich"


def test_the_console_is_built_on_first_use_and_can_be_replaced():
    from scar import output
    assert output.console is output.console
    sentinel = object()
    saved = output.console
    try:
        output.console = sentinel
        assert output.console is sentinel
    finally:
        output.console = saved
