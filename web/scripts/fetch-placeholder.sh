#!/usr/bin/env bash
# Download the pixiv VRM 1.0 sample model used as a stand-in until the real
# character models are placed in assets/models/{sora,yui,nana}.vrm.
#
# Model: VRM1_Constraint_Twist_Sample.vrm from pixiv/three-vrm
# License: VRM Public License 1.0 (redistributable). assets/models/ is gitignored.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DEST_DIR="$ROOT/assets/models"
DEST="$DEST_DIR/placeholder.vrm"
URL="https://raw.githubusercontent.com/pixiv/three-vrm/5a3242b66124386c32b085c6693d9059040e72e5/packages/three-vrm/examples/models/VRM1_Constraint_Twist_Sample.vrm"

mkdir -p "$DEST_DIR"
if [[ -s "$DEST" && "${1:-}" != "--force" ]]; then
  echo "already present: $DEST (use --force to re-download)"
  exit 0
fi

tmp="$(mktemp "$DEST_DIR/.placeholder.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
curl -fL --retry 3 --connect-timeout 15 -o "$tmp" "$URL"

# sanity check: a VRM is a binary glTF ("glTF" magic)
if [[ "$(head -c 4 "$tmp")" != "glTF" ]]; then
  echo "downloaded file is not a binary glTF/VRM" >&2
  exit 1
fi
chmod 644 "$tmp"
mv "$tmp" "$DEST"
trap - EXIT
echo "saved $DEST ($(du -h "$DEST" | cut -f1))"
