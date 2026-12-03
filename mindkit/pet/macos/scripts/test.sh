#!/bin/sh
# The tests of PetCore (../core), with Swift Testing from the Command Line Tools (XCTest comes only with Xcode). The
# flags find Testing.framework there; the cross-import overlay with Foundation is not shipped with the tools.
set -eu
cd "$(dirname "$0")/../../core"
F=$(xcode-select -p)/Library/Developer/Frameworks
exec swift test -Xswiftc -F -Xswiftc "$F" -Xswiftc -Xfrontend -Xswiftc -disable-cross-import-overlays \
    -Xlinker -F -Xlinker "$F" -Xlinker -rpath -Xlinker "$F" "$@"
