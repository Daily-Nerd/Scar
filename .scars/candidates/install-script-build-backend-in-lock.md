---
id: 0
type: landmine
title: The reusable workflow installs with build isolation off, so the build backend must stay in uv.lock
severity: medium
confidence: 0.85
created: 2026-12-14
authors: ["claude-code"]
anchors:
  - path: .github/scripts/install-scar.sh
  - path: pyproject.toml
    # the build dependency group lives here
evidence:
  - issue: 520
expires:
  condition: "the install script builds the project some other way, or the build group is dropped on purpose"
  review_after: 2027-03-14
status: candidate
---

The reusable workflow installs scar and its dependencies from uv.lock with
`pip install --require-hashes`, then builds the project itself with
`--no-build-isolation --no-index`. With isolation on, uv would fetch hatchling
fresh from PyPI with no hash check, which reopens the hole #520 closed. So
hatchling and its dependencies come from the `build` dependency group in
pyproject.toml, exported from the lock with the rest.

If you remove that group or bump the build backend without re-locking, the
install fails at the project build step. A release tag older than this change
has no build group in its lock, so `scar-version` pointing at it fails by
design: it cannot be installed with every byte verified. Also note that
`--require-hashes` accepts a file when any one listed hash matches, so a
tamper test must change every hash of a package, not one.
