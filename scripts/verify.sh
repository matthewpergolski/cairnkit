#!/usr/bin/env bash
# Run all checks. Use this before each commit and in any CI.
# VERIFY_SHARD=K/N runs only shard K of the tests; CI splits the suite this
# way. The checks that do not depend on the tests run in shard 1 only.
set -euo pipefail
cd "$(dirname "$0")/.."
shard="${VERIFY_SHARD:-1/1}"
if [ "${shard%%/*}" = 1 ]; then
  uv run --group dev ruff check .
  uv run --group dev ruff format --check .
  uv run memory docs --check
fi
# Most tests run side by side, one per processor and 4 at most. Tests marked `alone`
# depend on real time or on the process list, so they run after that, one at a time.
side=0 alone=0
uv run --group dev pytest --shard="$shard" -m "not alone" -n auto --maxprocesses=4 "$@" || side=$?
uv run --group dev pytest --shard="$shard" -m alone "$@" || alone=$?
# Code 5 means that no test matched. One part can be empty when you name the tests to run.
# Without names, an empty part is a lost check.
if [ $# -gt 0 ] && [ "$side$alone" != 55 ]; then
  [ "$side" != 5 ] || side=0
  [ "$alone" != 5 ] || alone=0
fi
[ "$side" = 0 ] || exit "$side"
exit "$alone"
