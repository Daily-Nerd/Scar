#!/usr/bin/env bash
# Install scar and every dependency from a locked checkout, verified by hash.
# Called by the reusable workflow (.github/workflows/scar.yml), once per job,
# and by the composite action (action.yml), on its own checkout (#525).
#
#   install-scar.sh <source-dir>
#
# <source-dir> is a Scar checkout that carries uv.lock: the caller's own
# checkout (from-checkout), Scar cloned at the release tag (scar-version), or
# the action's own files (github.action_path, at the ref the caller pinned).
# Env: SYMBOLS=true adds the [symbols] extra; SCAR_VERSION, when set, must be
# the version of that checkout. RUNNER_TEMP and GITHUB_PATH come from Actions.
#
# Nothing resolves fresh from an index. uv export --locked reads the lock and
# refuses a lock that disagrees with pyproject.toml. pip install
# --require-hashes then refuses any file whose hash is not in the lock, so a
# compromised release of a dependency fails the job. The project itself is
# built from <source-dir> with no index and no isolation: its build backend
# comes from the lock too (the build dependency group).
set -euo pipefail

src=${1:?usage: install-scar.sh <source-dir>}
venv="$RUNNER_TEMP/scar-venv"
reqs="$RUNNER_TEMP/scar-requirements.txt"

if [ ! -f "$src/uv.lock" ]; then
  echo "::error::$src has no uv.lock, so scar cannot be installed with hash verification" >&2
  exit 1
fi

if [ -n "${SCAR_VERSION:-}" ]; then
  have=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$src/pyproject.toml" | head -n 1)
  if [ "$have" != "$SCAR_VERSION" ]; then
    echo "::error::scar $SCAR_VERSION was requested but this checkout is $have, and only the checkout has a lock to verify against. Pin the ref (the workflow or action @ref) to the release $SCAR_VERSION instead." >&2
    exit 1
  fi
fi

extra=()
if [ "${SYMBOLS:-true}" = "true" ]; then extra=(--extra symbols); fi

uv export --locked --project "$src" --no-default-groups --group build \
  ${extra[@]+"${extra[@]}"} --no-emit-project --format requirements-txt --output-file "$reqs"

uv venv --quiet "$venv"
export VIRTUAL_ENV="$venv"
uv pip install --require-hashes --no-deps -r "$reqs"
uv pip install --no-deps --no-build-isolation --no-index "$src"

# Last, so a failed install never leaves a half-built environment on PATH.
echo "$venv/bin" >> "$GITHUB_PATH"
