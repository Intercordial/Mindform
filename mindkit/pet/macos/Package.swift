// swift-tools-version:6.0
// The Mindform desktop pet for macOS, in Swift and AppKit. Builds with the Command Line Tools alone (no Xcode):
// `swift build -c release`, then `scripts/bundle.sh` makes `Mindform Pet.app`. See README.md.

import PackageDescription

let package = Package(
    name: "MindformPet",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "MindformPet", targets: ["MindformPet"]),
    ],
    targets: [
        // What can be tested without a screen: the Patchbay node, the settings, the skin, the animation, the places,
        // the letters, the geometry of walking.
        .target(name: "PetCore"),
        // The app: windows, the menu-bar item, the camera and the screen.
        .executableTarget(name: "MindformPet", dependencies: ["PetCore"]),
        .testTarget(name: "PetCoreTests", dependencies: ["PetCore"]),
    ],
    swiftLanguageModes: [.v5]
)
