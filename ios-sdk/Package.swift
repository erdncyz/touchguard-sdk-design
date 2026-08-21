// swift-tools-version: 6.0
import PackageDescription

// Two products for the same reason as the Android side's two Gradle modules: the engine must be
// runnable, and therefore verifiable, without a simulator. TouchGuardCore imports nothing but the
// standard library, so `swift test` on a Mac exercises the real detection code — including the
// shared parity vectors — rather than a mock of it.
//
// macOS is listed as a supported platform *only* so that core can be tested on the host. The
// UIKit-dependent files in the TouchGuard target are compiled behind `#if canImport(UIKit)`, so on
// macOS the platform shell degrades to its injectable seams and the facade still builds.
let package = Package(
    name: "TouchGuard",
    platforms: [
        .iOS(.v14),
        .macOS(.v12),
    ],
    products: [
        .library(name: "TouchGuardCore", targets: ["TouchGuardCore"]),
        .library(name: "TouchGuard", targets: ["TouchGuard"]),
    ],
    targets: [
        .target(
            name: "TouchGuardCore",
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "TouchGuard",
            dependencies: ["TouchGuardCore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .testTarget(
            name: "TouchGuardCoreTests",
            dependencies: ["TouchGuardCore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .testTarget(
            name: "TouchGuardTests",
            dependencies: ["TouchGuard", "TouchGuardCore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
    ]
)
