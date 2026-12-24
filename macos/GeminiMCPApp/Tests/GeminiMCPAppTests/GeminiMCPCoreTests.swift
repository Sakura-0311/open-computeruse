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

    func testStartupCancellationTargetsOnlyThePinnedLaunch() {
        let owned = NSObject()
        let other = NSObject()
        XCTAssertEqual(StartupCancellationTarget.choose(owned, current: owned, running: true,
                                                        waiting: true, managed: false), .stopLauncher)
        XCTAssertEqual(StartupCancellationTarget.choose(owned, current: owned, running: true,
                                                        waiting: false, managed: true), .stopManaged)
        XCTAssertEqual(StartupCancellationTarget.choose(owned, current: owned, running: true,
                                                        waiting: false, managed: false), .observe)
        XCTAssertEqual(StartupCancellationTarget.choose(owned, current: owned, running: false,
                                                        waiting: true, managed: true), .observe)
        XCTAssertEqual(StartupCancellationTarget.choose(owned, current: other, running: true,
                                                        waiting: true, managed: true), .observe)
        XCTAssertEqual(StartupCancellationTarget.choose(owned, current: nil, running: true,
                                                        waiting: true, managed: false), .observe)
    }

    func testOnlyApplicationProcessAndDescendantsAreManaged() {
        let parents = [203: 202, 202: 201, 201: 1, 301: 1, 404: 405, 405: 404]
        func owns(_ pid: Int?, _ launcher: Int? = 201) -> Bool {
            HubProcessOwnership.owns(hubPID: pid, launchPID: launcher, parent: { parents[$0] })
        }
        XCTAssertTrue(owns(201)) // exec-style launch
        XCTAssertTrue(owns(203)) // uv/uvx wrapper
        XCTAssertFalse(owns(301)) // same-version CLI started elsewhere
        XCTAssertFalse(owns(404)) // corrupt or unstable ancestry cannot authorize
        XCTAssertFalse(owns(nil))
        XCTAssertFalse(owns(201, nil))
        XCTAssertFalse(owns(203, 1))
    }

    func testAllNineLocalesLoadAndFallbackToEnglish() throws {
        let dir = repoLocalesDirectory()
        let store = LocalizationStore(localesDirectory: dir, preferredLocale: "ja-JP")
        XCTAssertEqual(store.loadedLocaleCodes.count, 9)
        XCTAssertEqual(store.currentLocale, "ja-JP")
        let dictionaries = LocalizationStore.loadDictionaries(from: dir)
        for locale in LocalizationStore.supportedLocales {
            XCTAssertFalse(dictionaries[locale.code]?["mac.status.external_read_only"]?.isEmpty ?? true)
        }
        XCTAssertEqual(store.string("mac.brand_name"), "opencomputeruse")
        XCTAssertTrue(store.string("mac.status.running", args: ["8001"]).contains("8001"))

        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["zh-Hant-TW", "en-US"]), "zh-TW")
        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["zh-Hans-CN", "en-US"]), "zh-CN")
        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["fr-CA"]), "fr-FR")
        XCTAssertEqual(LocalizationStore.resolvePreferredLocale(from: ["es-ES"]), "en-US")

        let partialDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("gcu-locale-test-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: partialDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: partialDir) }

        try Data(#"{"mac.brand_name":"Open Computer Use","mac.action.start":"Start"}"#.utf8)
            .write(to: partialDir.appendingPathComponent("en-US.json"))
        try Data(#"{"mac.brand_name":"Open Computer Use"}"#.utf8)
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

        let uvxOnly = PathProber.probeUVLaunchers(
            environment: ["PATH": "/custom/bin"],
            homeDirectory: "/Users/alice",
            isExecutable: { $0 == "/custom/bin/uvx" }
        )
        XCTAssertTrue(uvxOnly.isAvailable)
        XCTAssertNil(uvxOnly.uv)
        XCTAssertEqual(uvxOnly.uvx, "/custom/bin/uvx")

        let uvOnly = PathProber.probeUVLaunchers(
            environment: ["PATH": ""],
            homeDirectory: "/Users/alice",
            isExecutable: { $0 == "/Users/alice/.local/bin/uv" }
        )
        XCTAssertTrue(uvOnly.isAvailable)
        XCTAssertNil(uvOnly.uvx)

        let neither = PathProber.probeUVLaunchers(environment: ["PATH": ""], isExecutable: { _ in false })
        XCTAssertFalse(neither.isAvailable)

        let standalone = PathProber.buildDaemonLaunchPlan(
            uvPath: uvxOnly.uv,
            projectDir: nil,
            uvxPath: uvxOnly.uvx,
            expectedVersion: "3.8.0",
            fileExists: { _ in false }
        )
        XCTAssertEqual(standalone?.executablePath, "/custom/bin/uvx")
        XCTAssertEqual(standalone?.arguments, ["--from", "open-computeruse==3.8.0", "open-computeruse", "--stop-on-stdin"])

        let local = PathProber.buildDaemonLaunchPlan(
            uvPath: "/opt/homebrew/bin/uv",
            projectDir: URL(fileURLWithPath: "/project"),
            expectedVersion: "3.8.0",
            projectVersionMatches: { _, _ in true },
            fileExists: { _ in true }
        )
        XCTAssertEqual(local?.arguments, ["--directory", "/project", "run", "python", "-m", "open_computeruse", "--stop-on-stdin"])

        let fallback = PathProber.buildDaemonLaunchPlan(
            uvPath: "/opt/homebrew/bin/uv",
            projectDir: nil,
            expectedVersion: "3.8.0",
            fileExists: { _ in false }
        )
        XCTAssertEqual(fallback?.arguments, ["tool", "run", "--from", "open-computeruse==3.8.0", "open-computeruse", "--stop-on-stdin"])

        let doctor = PathProber.buildDoctorLaunchPlan(
            uvPath: uvxOnly.uv,
            projectDir: nil,
            uvxPath: uvxOnly.uvx,
            expectedVersion: "3.8.0",
            fileExists: { _ in false }
        )
        XCTAssertEqual(doctor?.executablePath, "/custom/bin/uvx")
        XCTAssertEqual(doctor?.arguments, ["--from", "open-computeruse==3.8.0", "open-computeruse", "--mac-doctor"])
    }
}
