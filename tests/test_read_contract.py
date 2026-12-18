"""The frontmatter read contract (#532).

Batch B1 adds only the provenance guard of the parity snapshot generator;
the reader tests land with the reader fix.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parity import snapshot  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


def test_snapshot_generator_asserts_provenance():
    ok = Path("/x/site-packages/scar/model.py")
    snapshot.assert_provenance(ok, "0.40.0", REPO)  # the released wheel passes
    with pytest.raises(SystemExit):
        snapshot.assert_provenance(REPO / "src" / "scar" / "model.py", "0.40.0", REPO)
    with pytest.raises(SystemExit):
        snapshot.assert_provenance(ok, "0.41.0", REPO)
