#!/bin/sh
# Build the app and put it together: .build/Mindform Pet.app, signed ad hoc. Needs the Command Line Tools only.
#
#   scripts/bundle.sh                 build (release) and bundle
#   scripts/bundle.sh --install       and copy it to /Applications/Mindform Pet (Swift).app
set -eu
cd "$(dirname "$0")/.."
VERSION=$(cat ../../../VERSION 2>/dev/null || echo 0.1.0)
APP=".build/Mindform Pet.app"

swift build -c release
BIN=$(swift build -c release --show-bin-path)/MindformPet

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/MindformPet"
sed "s/@VERSION@/$VERSION/g" scripts/Info.plist > "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"
# ad hoc: runs on the Mac it was built on. Each new build is a new signature: macOS asks again for the screen and
# the camera, and the old grant shows in System Settings until removed.
codesign --force --sign - --entitlements scripts/entitlements.plist --options runtime "$APP"
echo "built: $APP"

if [ "${1:-}" = "--install" ]; then
    DEST="/Applications/Mindform Pet (Swift).app"
    rm -rf "$DEST"
    cp -R "$APP" "$DEST"
    echo "installed: $DEST"
fi
