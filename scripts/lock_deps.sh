#!/usr/bin/env bash
# Locks the Python dependencies with every transitive package and its sha256 hashes.
#   <folder>/requirements.in  ->  <folder>/requirements.txt   for quickstart/python, alert-bot, daily-brief, tests
# The locks are universal (Linux, macOS, Windows; Python 3.10+), so the README instructions work everywhere:
#   pip install --require-hashes -r requirements.txt
# Needs uv (https://docs.astral.sh/uv/). tests/test_dependency_locks.py checks the result.
#   scripts/lock_deps.sh            lock again with the pinned direct versions (transitive ones kept where possible)
#   scripts/lock_deps.sh --upgrade  take the newest transitive versions that fit the pins
set -euo pipefail
cd "$(dirname "$0")/.."
extra=()
[[ "${1:-}" == "--upgrade" ]] && extra=(--upgrade)
common=(--universal --generate-hashes --python-version 3.10 --quiet "${extra[@]}")
for dir in quickstart/python alert-bot daily-brief tests; do
  (cd "$dir" && uv pip compile requirements.in -o requirements.txt "${common[@]}")
  echo "Locked: $dir/requirements.txt ($(grep -cE '^[A-Za-z0-9_.-]+(\[[^]]*\])?==' "$dir/requirements.txt") packages)"
done
