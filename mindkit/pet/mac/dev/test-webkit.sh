#!/bin/sh
# The same tests in WebKit, the engine of the app's webview on macOS, in Playwright's container (its browsers
# need system libraries that this machine may not have). The image must match playwright-core in package.json.
set -eu
# The whole of mindkit/pet is mounted: the page is the module's (../module/web).
kit=$(cd "$(dirname "$0")/../.." && pwd)
exec docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e PET_BROWSER=webkit -e PET_SHOTS="${PET_SHOTS:-0}" \
  -v "$kit":/kit -w /kit/mac mcr.microsoft.com/playwright:v1.64.1-noble node --test dev/test.mjs
