// swift-tools-version:6.0
// PetCore: what the faces of the pet module share and what can be tested without a screen: the Patchbay node (Link),
// the address and the place, the skin, the animation, the geometry of walking, the places, the letters, the HTTP of
// glance, skin and act (Glance), and what a face keeps (Cache). Foundation, CoreGraphics and ImageIO only, so the Mac
// app (`../macos`, Command Line Tools only) and the iPhone and Watch apps (`../ios`, Xcode) build the same code.
// See docs/Mobile.md of the Mindform repository.

import PackageDescription

let package = Package(
    name: "PetCore",
    platforms: [.macOS(.v14), .iOS(.v17), .watchOS(.v10)],
    products: [
        .library(name: "PetCore", targets: ["PetCore"]),
    ],
    targets: [
        .target(name: "PetCore"),
        .testTarget(name: "PetCoreTests", dependencies: ["PetCore"]),
    ],
    swiftLanguageModes: [.v5]
)
