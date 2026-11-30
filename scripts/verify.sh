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
uv run --group dev pytest --shard="$shard" "$@"
