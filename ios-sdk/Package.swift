// swift-tools-version: 6.0

import PackageDescription

let package = Package(
    name: "TouchGuard",
    platforms: [
        .iOS(.v14),
        .macOS(.v12),
    ],
    products: [
        .library(name: "TouchGuardCore", targets: ["TouchGuardCore"]),
        .library(name: "TouchGuard", targets: ["TouchGuard"]),

        .library(name: "TouchGuardTransport", targets: ["TouchGuardTransport"]),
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
        .target(
            name: "TouchGuardTransport",
            dependencies: ["TouchGuard", "TouchGuardCore"],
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
        .testTarget(
            name: "TouchGuardTransportTests",
            dependencies: ["TouchGuardTransport", "TouchGuard", "TouchGuardCore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
    ]
)
