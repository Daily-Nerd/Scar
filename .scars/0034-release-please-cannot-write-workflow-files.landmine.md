---
id: 34
type: landmine
title: release-please extra-files under .github/workflows/ break every release
severity: high
confidence: 0.9
created: 2026-12-01
authors: ["claude-code"]
promoted_by: Kibukx
promoted_by_source: git-config-interactive
promoted_from: candidates/release-please-cannot-write-workflow-files.md
anchors:
  - path: release-please-config.json
  - path: .github/workflows/scar.yml
evidence:
  - issue: 449
  - pr: 450
  - note: every release run on main failed with "release-please failed: Error adding to tree" after PR 450 listed scar.yml in extra-files
expires:
  condition: "release-please runs with a token that has the workflows scope, or GitHub lets GITHUB_TOKEN write workflow files"
  review_after: 2027-06-01
status: active
---

Adding `.github/workflows/scar.yml` to `extra-files` so its `scar-version`
default tracked releases looked harmless. release-please runs with
GITHUB_TOKEN, and GitHub never lets that token write anything under
`.github/workflows/`, so every release run failed with `Error adding to tree`
(issue #449, PR #450).

Keep workflow files out of `extra-files`. The reusable workflow has no
release-managed default: callers pin `scar-version` themselves, and Scar's own
review queue passes `from-checkout: true` (#461), so no secret is needed. `action.yml` sits at the repo root, so its
release-managed default is fine. A test in `tests/test_docs.py` fails if any
extra-files path starts with `.github/`.
