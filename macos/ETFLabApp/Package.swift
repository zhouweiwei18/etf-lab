// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "ETFLabApp",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "ETFLabApp", targets: ["ETFLabApp"])
    ],
    dependencies: [],
    targets: [
        .executableTarget(
            name: "ETFLabApp",
            dependencies: []
        )
    ]
)
