import Foundation
import XCTest
@testable import GeminiMCPCore

final class GeminiMCPCoreTests: XCTestCase {
    private func repoLocalesDirectory() -> URL {
        var cursor = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<8 {
            let candidate = cursor.appendingPathComponent("desktop/locales", isDirectory: true)
            if FileManager.default.fileExists(atPath: candidate.appendingPathComponent("zh-CN.json").path) {
                return candidate
            }
            cursor = cursor.deletingLastPathComponent()
        }
        return URL(fileURLWithPath: "desktop/locales", isDirectory: true)
    }

    func testAllNineLocalesLoadAndFallbackToEnglish() throws {
        let dir = repoLocalesDirectory()
        let store = LocalizationStore(localesDirectory: dir, preferredLocale: "ja-JP")
        XCTAssertEqual(store.loadedLocaleCodes.count, 9)
        XCTAssertEqual(store.currentLocale, "ja-JP")
        XCTAssertEqual(store.string("mac.brand_name"), "Gemini Computer Use")
        XCTAssertTrue(store.string("mac.status.running", args: ["8001"]).contains("8001"))

        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["zh-Hant-TW", "en-US"]), "zh-TW")
        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["zh-Hans-CN", "en-US"]), "zh-CN")
        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["fr-CA"]), "fr-FR")
        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["es-ES"]), "en-US")

        let partialDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("gcu-locale-test-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: partialDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: partialDir) }

        try Data(#"{"mac.brand_name":"Gemini Computer Use","mac.action.start":"Start"}"#.utf8)
            .write(to: partialDir.appendingPathComponent("en-US.json"))
        try Data(#"{"mac.brand_name":"Gemini Computer Use"}"#.utf8)
            .write(to: partialDir.appendingPathComponent("fr-FR.json"))

        let fallbackStore = LocalizationStore(localesDirectory: partialDir, preferredLocale: "fr-FR")
        XCTAssertEqual(fallbackStore.string("mac.action.start"), "Start")
    }

    func testHubAdminStatusAndTunnelJsonDecoding() throws {
        let statusJSON = Data("""
        {
          "ok": true,
          "pid": 12345,
          "version": "3.0.0",
          "access_mode": "safe",
          "coordination": {
            "online_count": 2,
            "online_agents": [
              {"agent_id": "gemini-oauth", "client_type": "oauth"},
              {"agent_id": "codex-stdio", "client_type": "stdio", "workspace": "/tmp/ws"}
            ],
            "lock_count": 1,
            "active_locks": [
              {"resource": "foreground_input", "lock_kind": "foreground_input", "holder_agent_id": "gemini-oauth", "implicit": true}
            ],
            "active_tasks": 3,
            "running_dispatches": 1,
            "emergency_stopped": false
          },
          "tunnel_extension": {
            "mode": "tailscale_funnel",
            "active": true,
            "public_url": "https://mac.tail123.ts.net",
            "mcp_url": "https://mac.tail123.ts.net/mcp",
            "funnel_running": true
          }
        }
        """.utf8)

        let decoded = try JSONDecoder().decode(HubAdminStatusResponse.self, from: statusJSON)
        XCTAssertTrue(decoded.ok)
        XCTAssertEqual(decoded.version, "3.0.0")
        XCTAssertEqual(decoded.coordination?.onlineCount, 2)
        XCTAssertEqual(decoded.coordination?.foregroundHolderAgentId, "gemini-oauth")
        XCTAssertEqual(decoded.tunnelExtension?.active, true)
        XCTAssertEqual(decoded.tunnelExtension?.mcpUrl, "https://mac.tail123.ts.net/mcp")

        let tunnelErrJSON = Data("""
        {
          "ok": false,
          "error": "tailscale_funnel_disabled",
          "preflight": {
            "ok": false,
            "code": "tailscale_funnel_disabled",
            "detail": "Enable Funnel in Tailscale admin.",
            "dns_name": "mac.tail123.ts.net",
            "public_base_url": null,
            "mcp_url": null
          },
          "tunnel_extension": {
            "mode": "standard",
            "active": false,
            "public_url": null,
            "mcp_url": null,
            "funnel_running": false
          }
        }
        """.utf8)
        let decodedTunnel = try JSONDecoder().decode(TunnelExtensionActionResponse.self, from: tunnelErrJSON)
        XCTAssertFalse(decodedTunnel.ok)
        XCTAssertEqual(decodedTunnel.preflight?.code, "tailscale_funnel_disabled")
    }

    func testPathProbingAndStandaloneUvxFallback() {
        let merged = PathProber.buildMergedEnvironment(
            base: ["PATH": "/usr/local/bin:/usr/bin"],
            homeDirectory: "/Users/alice"
        )
        let pathVal = merged["PATH"] ?? ""
        XCTAssertTrue(pathVal.hasPrefix("/Users/alice/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"))

        let foundUV = PathProber.probeUV(
            environment: ["PATH": ""],
            homeDirectory: "/Users/alice",
            isExecutable: { $0 == "/Users/alice/.local/bin/uv" }
        )
        XCTAssertEqual(foundUV, "/Users/alice/.local/bin/uv")

        let foundTS = PathProber.probeTailscale(
            environment: ["PATH": ""],
            homeDirectory: "/Users/alice",
            isExecutable: { $0 == "/Applications/Tailscale.app/Contents/MacOS/Tailscale" }
        )
        XCTAssertEqual(foundTS, "/Applications/Tailscale.app/Contents/MacOS/Tailscale")

        let standalone = PathProber.buildDaemonLaunchPlan(
            uvPath: "/opt/homebrew/bin/uv",
            projectDir: nil,
            uvxPath: "/opt/homebrew/bin/uvx",
            fileExists: { _ in false }
        )
        XCTAssertEqual(standalone?.executablePath, "/opt/homebrew/bin/uvx")
        XCTAssertEqual(standalone?.arguments, ["gemini-computer-use-mcp"])

        let doctor = PathProber.buildDoctorLaunchPlan(
            uvPath: "/opt/homebrew/bin/uv",
            projectDir: nil,
            uvxPath: "/opt/homebrew/bin/uvx",
            fileExists: { _ in false }
        )
        XCTAssertEqual(doctor?.arguments, ["gemini-computer-use-mcp", "--mac-doctor"])
    }
}
