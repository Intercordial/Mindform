#!/usr/bin/env bash
# Build the Lean spec (spec/lean), regenerate the golden sets into a scratch directory and compare them
# with the committed ones, then list the axioms every theorem depends on (the M12 report needs the list).
#
#   scripts/lean_check.sh            build + golden diff + axioms
#   scripts/lean_check.sh --update   also rewrite testdata/lean_golden/ from the build
#
# Needs `lake` and `lean` on PATH (elan; the toolchain is spec/lean/lean-toolchain). Core Lean only: no
# network is needed after the toolchain is installed.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/spec/lean"

echo "== lake build"
lake build 2>&1 | grep -v '^⚠\|^✔\|^ℹ\|^trace' || true
lake build >/dev/null

echo "== golden sets"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
lake exe golden "$TMP" >/dev/null
if [ "${1:-}" = "--update" ]; then
  cp "$TMP"/*.json "$ROOT/testdata/lean_golden/"
  echo "updated testdata/lean_golden/"
fi
for f in "$TMP"/*.json; do
  name="$(basename "$f")"
  if cmp -s "$f" "$ROOT/testdata/lean_golden/$name"; then
    echo "same: testdata/lean_golden/$name"
  else
    echo "DIFFERS: testdata/lean_golden/$name (run scripts/lean_check.sh --update to accept)"
    exit 1
  fi
done

echo "== axioms (#print axioms of every theorem)"
lake env lean --run scripts/Axioms.lean
