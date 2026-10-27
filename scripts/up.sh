#!/usr/bin/env bash
# Start the Mindform demo: Sora, Yui and Nana in Xirang (Sora's house is plot (0,0), the meadow (1,0)).
#
#   ./scripts/up.sh                 # demo profile: Claude Sonnet 5.5 for conversation, Haiku 5.5 in the background
#   ./scripts/up.sh --tailscale     # also reachable from your phone through `tailscale serve` (see docs/GUIDE.md)
#   ./scripts/up.sh --profile dev   # DeepSeek for everything (cheap)
#   ./scripts/up.sh --profile test  # offline stand-in backend (free; minds only echo)
#
# Run it from your normal (interactive) shell on the server so the API keys from ~/.bashrc are present.
# Then, on your Mac:  ssh -L 8770:localhost:8770 <server>   and open http://localhost:8770/
# The registry node (8772) and the plot server (8773) listen on 127.0.0.1 only (see --xirang-public).
set -euo pipefail
cd "$(dirname "$0")/.."

uv sync -q
for m in sora yui nana; do
  [ -f "var/minds/$m/mind.toml" ] || uv run mindform birth "$m"
done
if ! docker image inspect mindform-sandbox:0.1 >/dev/null 2>&1; then
  echo "building the sandbox image (once)…"
  docker build -q -t mindform-sandbox:0.1 sandbox/ >/dev/null
fi
if [ ! -f web/dist/index.html ] || [ -n "$(find web/src web/motions web/index.html web/pet.html web/package.json web/vite.config.ts -newer web/dist/index.html -print -quit 2>/dev/null)" ]; then
  echo "building the web view…"
  (cd web && npm install --silent && npm run build --silent)
fi
[ -f assets/models/placeholder.vrm ] || bash web/scripts/fetch-placeholder.sh >/dev/null
for f in sora yui nana; do
  [ -f "assets/models/$f.vrm" ] || missing="${missing:-} $f.vrm"
done
[ -n "${missing:-}" ] && echo "note: character models missing in assets/models/:${missing} (placeholders are used; see docs/GUIDE.md)"

exec uv run mindform up sora yui nana --profile demo --chat sora --registry-port 8772 --plot-port 8773 "$@"
