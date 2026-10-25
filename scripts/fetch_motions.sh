#!/usr/bin/env bash
# Rebuild the motion library: download the motion-capture sources listed in
# assets/motions/manifest.json into var/motions-src/ (gitignored) and bake them,
# retargeted to the VRM humanoid, into web/motions/*.json (committed).
# Needs node and `cd web && npm install` (the scripts use three.js from web/node_modules).
#
#   bash scripts/fetch_motions.sh            # fetch what is missing, bake everything
#   bash scripts/fetch_motions.sh --force    # re-download too
set -euo pipefail
cd "$(dirname "$0")/.."
node scripts/motions/fetch.mjs "$@"
node scripts/motions/bake.mjs
echo "baked into web/motions/; rebuild the client: cd web && npm run build"
