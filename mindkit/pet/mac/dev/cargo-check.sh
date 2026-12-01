#!/bin/sh
# Compile-check the Rust side on Linux, in a throwaway container (nothing is installed on this machine).
#
#   dev/cargo-check.sh            cargo check for Linux: the code, tauri.conf.json and the capabilities
#   dev/cargo-check.sh macos      cargo check for aarch64-apple-darwin as well: type-checks the macOS code paths
#                                 of this app and of its dependencies, without linking
#   dev/cargo-check.sh -- CMD…    run CMD in the container instead
#
# The cargo registry and the build output are kept in dev/.cache. The whole of mindkit/pet is mounted: the page the
# app shows is the module's (../module/web), and the build takes it in.
set -eu
pet=$(cd "$(dirname "$0")/.." && pwd)
kit=$(cd "$pet/.." && pwd)
image=mindform-pet-check
mkdir -p "$pet/dev/.cache/cargo" "$pet/dev/.cache/target"
docker build -q -t "$image" -f "$pet/dev/Dockerfile.check" "$pet/dev" >/dev/null

case "${1:-}" in
  --) shift; set -- "$@" ;;
  macos) set -- sh -c 'cargo check && cargo check --target aarch64-apple-darwin' ;;
  *) set -- cargo check ;;
esac

exec docker run --rm --user "$(id -u):$(id -g)" \
  -v "$kit":/kit -w /kit/mac/src-tauri \
  -e HOME=/tmp -e CARGO_HOME=/kit/mac/dev/.cache/cargo -e CARGO_TARGET_DIR=/kit/mac/dev/.cache/target \
  "$image" "$@"
