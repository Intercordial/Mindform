#!/bin/sh
# Run the real app once, without a screen, and look at what it did.
#
# The app is built for Linux (a debug build, in the container of dev/cargo-check.sh) and started under Xvfb,
# pointed at dev/server.mjs running on this machine. This exercises what the browser tests cannot: the Rust side
# starting up (tray, plugins), the page loading in a WebKit webview with Tauri's script, and the window commands
# going through the capability file for real. The pointer is moved over the empty part of the window, over the
# pet, and the pet is clicked. It prints the window the app made and what the page reported at each step (the
# page is opened with &log), and writes a screenshot to dev/shots/linux-app.png.
#
# Linux is not macOS: this says nothing about transparency, the Dock, Spaces or how dragging feels.
set -eu
pet=$(cd "$(dirname "$0")/.." && pwd)
image=mindform-pet-check
port=18715
pet_port=18716
out="$pet/dev/.cache/smoke"
mkdir -p "$out" "$pet/dev/shots" "$pet/dev/.cache/cargo" "$pet/dev/.cache/target"
docker build -q -t "$image" -f "$pet/dev/Dockerfile.check" "$pet/dev" >/dev/null

node "$pet/dev/server.mjs" --port $port --pet-port $pet_port --key smoke </dev/null >"$out/server.log" 2>&1 &
server=$!
trap 'kill $server 2>/dev/null' EXIT

page="http://127.0.0.1:$port/?url=ws%3A%2F%2F127.0.0.1%3A$pet_port%2F&key=smoke&log"
docker run --rm --network host --user "$(id -u):$(id -g)" \
  -v "$(cd "$pet/.." && pwd)":/kit -w /kit/mac/src-tauri \
  -e HOME=/tmp -e CARGO_HOME=/kit/mac/dev/.cache/cargo -e CARGO_TARGET_DIR=/kit/mac/dev/.cache/target \
  -e TAURI_CONFIG="{\"build\":{\"devUrl\":\"$page\"}}" -e CONTROL="http://127.0.0.1:$port/control" \
  -e WEBKIT_DISABLE_COMPOSITING_MODE=1 -e WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1 -e NO_AT_BRIDGE=1 \
  "$image" sh -c '
    cargo build 2>&1 | tail -1
    xvfb-run -a -s "-screen 0 1280x800x24" sh -c "
      /kit/mac/dev/.cache/target/debug/mindform-pet >/kit/mac/dev/.cache/smoke/app.log 2>&1 &
      app=\$!
      sleep 6
      echo \"--- windows\"
      xwininfo -root -tree | grep -i -E \"mindform|pet\" || echo \"(no window of the app)\"
      eval \$(xdotool search --name \"^Mindform Pet\$\" getwindowgeometry --shell | grep -E \"^(X|Y|WIDTH|HEIGHT)=\")
      curl -s -d \"say Hello from the fake module\" \$CONTROL >/dev/null
      xdotool mousemove \$((X + 40)) \$((Y + 40)); sleep 2          # the empty room above the pet
      xdotool mousemove \$((X + WIDTH / 2)) \$((Y + HEIGHT - 50)); sleep 2   # the pet
      xdotool click 1; sleep 2                                      # a click: the line to type in
      import -window root /kit/mac/dev/shots/linux-app.png
      kill \$app
    "
  '
echo "--- the app's own output"
cat "$out/app.log"
echo "--- the fake module and the page"
grep -E "^  " "$out/server.log"
