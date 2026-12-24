// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "GeminiMCPApp",
    platforms: [
        .macOS(.v13),
    ],
    products: [
        .library(
            name: "GeminiMCPCore",
            targets: ["GeminiMCPCore"]
        ),
        .executable(
            name: "GeminiMCPApp",
            targets: ["GeminiMCPApp"]
        ),
    ],
    targets: [
        .target(
            name: "GeminiMCPCore",
            path: "Sources/GeminiMCPCore"
        ),
        .executableTarget(
            name: "GeminiMCPApp",
            dependencies: ["GeminiMCPCore"],
            path: "Sources/GeminiMCPApp"
        ),
        .testTarget(
            name: "GeminiMCPAppTests",
            dependencies: ["GeminiMCPCore"],
            path: "Tests/GeminiMCPAppTests"
        ),
    ]
)
