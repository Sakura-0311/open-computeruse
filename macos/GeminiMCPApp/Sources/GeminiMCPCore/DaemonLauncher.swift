import AppKit
import Foundation

public struct DaemonLaunchPlan: Equatable, Sendable {
    public let executablePath: String
    public let arguments: [String]
    public let workingDirectory: String?

    public init(executablePath: String, arguments: [String], workingDirectory: String?) {
        self.executablePath = executablePath
        self.arguments = arguments
        self.workingDirectory = workingDirectory
    }
}

public enum PathProber {
    public static let standardSearchPaths: [String] = [
        "~/.local/bin",
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]

    public static let uvCandidates: [String] = [
        "~/.local/bin/uv",
        "/opt/homebrew/bin/uv",
        "/usr/local/bin/uv",
    ]

    public static let uvxCandidates: [String] = [
        "~/.local/bin/uvx",
        "/opt/homebrew/bin/uvx",
        "/usr/local/bin/uvx",
    ]

    public static let tailscaleCandidates: [String] = [
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        "/opt/homebrew/bin/tailscale",
        "/usr/local/bin/tailscale",
    ]

    public static let uvInstallCommand = "curl -LsSf https://astral.sh/uv/install.sh | sh"

    public static func expandTilde(_ path: String, homeDirectory: String = NSHomeDirectory()) -> String {
        if path == "~" {
            return homeDirectory
        }
        if path.hasPrefix("~/") {
            return homeDirectory + String(path.dropFirst(1))
        }
        return path
    }

    public static func buildMergedEnvironment(
        base: [String: String] = ProcessInfo.processInfo.environment,
        homeDirectory: String = NSHomeDirectory()
    ) -> [String: String] {
        var env = base
        var ordered: [String] = []
        var seen: Set<String> = []

        let extraDirs = standardSearchPaths.map { expandTilde($0, homeDirectory: homeDirectory) }
            + ["/Applications/Tailscale.app/Contents/MacOS"]
        let existingDirs = (base["PATH"] ?? "")
            .split(separator: ":")
            .map(String.init)
            .filter { !$0.isEmpty }

        for dir in extraDirs + existingDirs {
            if !dir.isEmpty && seen.insert(dir).inserted {
                ordered.append(dir)
            }
        }
        env["PATH"] = ordered.joined(separator: ":")
        return env
    }

    public static func probeExecutable(
        candidates: [String],
        extraPathEntries: [String] = [],
        binaryName: String,
        homeDirectory: String = NSHomeDirectory(),
        isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }
    ) -> String? {
        var toCheck: [String] = candidates.map { expandTilde($0, homeDirectory: homeDirectory) }
        for dir in extraPathEntries where !dir.isEmpty {
            toCheck.append((dir as NSString).appendingPathComponent(binaryName))
        }
        for path in toCheck {
            if isExecutable(path) {
                return path
            }
        }
        return nil
    }

    public static func probeUV(
        environment: [String: String] = ProcessInfo.processInfo.environment,
        homeDirectory: String = NSHomeDirectory(),
        isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }
    ) -> String? {
        let pathDirs = (environment["PATH"] ?? "").split(separator: ":").map(String.init)
        return probeExecutable(
            candidates: uvCandidates,
            extraPathEntries: pathDirs,
            binaryName: "uv",
            homeDirectory: homeDirectory,
            isExecutable: isExecutable
        )
    }

    public static func probeTailscale(
        environment: [String: String] = ProcessInfo.processInfo.environment,
        homeDirectory: String = NSHomeDirectory(),
        isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }
    ) -> String? {
        let pathDirs = (environment["PATH"] ?? "").split(separator: ":").map(String.init)
        return probeExecutable(
            candidates: tailscaleCandidates,
            extraPathEntries: pathDirs,
            binaryName: "tailscale",
            homeDirectory: homeDirectory,
            isExecutable: isExecutable
        )
    }

    public static func buildDaemonLaunchPlan(
        uvPath: String?,
        projectDir: URL?,
        uvxPath: String? = nil,
        fileExists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }
    ) -> DaemonLaunchPlan? {
        if let projectDir {
            let pyproject = projectDir.appendingPathComponent("pyproject.toml").path
            if fileExists(pyproject), let uvPath {
                return DaemonLaunchPlan(
                    executablePath: uvPath,
                    arguments: ["--directory", projectDir.path, "run", "python", "-m", "gemini_computer_use"],
                    workingDirectory: projectDir.path
                )
            }
        }
        if let uvxPath {
            return DaemonLaunchPlan(
                executablePath: uvxPath,
                arguments: ["gemini-computer-use-mcp"],
                workingDirectory: nil
            )
        }
        if let uvPath {
            return DaemonLaunchPlan(
                executablePath: uvPath,
                arguments: ["tool", "run", "--from", "gemini-computer-use-mcp", "gemini-computer-use-mcp"],
                workingDirectory: nil
            )
        }
        return nil
    }

    public static func buildDoctorLaunchPlan(
        uvPath: String?,
        projectDir: URL?,
        uvxPath: String? = nil,
        fileExists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }
    ) -> DaemonLaunchPlan? {
        guard let base = buildDaemonLaunchPlan(
            uvPath: uvPath,
            projectDir: projectDir,
            uvxPath: uvxPath,
            fileExists: fileExists
        ) else {
            return nil
        }
        return DaemonLaunchPlan(
            executablePath: base.executablePath,
            arguments: base.arguments + ["--mac-doctor"],
            workingDirectory: base.workingDirectory
        )
    }
}

@MainActor
public final class DaemonLauncher: ObservableObject {
    @Published public private(set) var isRunning: Bool = false
    @Published public private(set) var isTransitioning: Bool = false
    @Published public private(set) var statusResponse: HubAdminStatusResponse?
    @Published public private(set) var tunnelState: TunnelExtensionState?
    @Published public private(set) var preflightInfo: TailscalePreflightInfo?
    @Published public private(set) var tccStatus: TccStatus = TccPermissions.currentStatus()
    @Published public private(set) var uvFound: Bool = true
    @Published public private(set) var uvPath: String?
    @Published public private(set) var tailscalePath: String?
    @Published public private(set) var lastError: String?

    public let adminClient: HubAdminClient
    private var childProcess: Process?
    private var pollTimer: Timer?
    private var powerOffObserver: NSObjectProtocol?
    private var terminateObserver: NSObjectProtocol?

    public init(adminClient: HubAdminClient = HubAdminClient()) {
        self.adminClient = adminClient
        refreshLocalEnvironment()
        startPolling()
        installShutdownHooks()
    }

    public func refreshLocalEnvironment() {
        tccStatus = TccPermissions.currentStatus()
        let env = PathProber.buildMergedEnvironment()
        uvPath = PathProber.probeUV(environment: env)
        uvFound = uvPath != nil
        tailscalePath = PathProber.probeTailscale(environment: env)
    }

    public func discoverProjectDirectory() -> URL? {
        let env = ProcessInfo.processInfo.environment
        if let configured = env["GEMINI_MCP_PROJECT_DIR"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !configured.isEmpty {
            let candidate = URL(fileURLWithPath: (configured as NSString).expandingTildeInPath, isDirectory: true)
            if FileManager.default.fileExists(atPath: candidate.appendingPathComponent("pyproject.toml").path) {
                return candidate
            }
        }
        let bundleParent = Bundle.main.bundleURL.deletingLastPathComponent()
        if FileManager.default.fileExists(atPath: bundleParent.appendingPathComponent("pyproject.toml").path) {
            return bundleParent
        }
        return nil
    }

    public func startDaemon() async {
        refreshLocalEnvironment()
        if isRunning || isTransitioning {
            return
        }
        if await refreshStatusFromHub() {
            return
        }
        let env = PathProber.buildMergedEnvironment()
        let uvx = PathProber.probeExecutable(
            candidates: PathProber.uvxCandidates,
            extraPathEntries: (env["PATH"] ?? "").split(separator: ":").map(String.init),
            binaryName: "uvx"
        )
        guard let plan = PathProber.buildDaemonLaunchPlan(
            uvPath: uvPath,
            projectDir: discoverProjectDirectory(),
            uvxPath: uvx
        ) else {
            uvFound = false
            lastError = "uv not found."
            return
        }

        isTransitioning = true
        lastError = nil
        do {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: plan.executablePath)
            proc.arguments = plan.arguments
            proc.environment = env
            if let cwd = plan.workingDirectory {
                proc.currentDirectoryURL = URL(fileURLWithPath: cwd, isDirectory: true)
            }
            let pipe = Pipe()
            proc.standardInput = pipe
            proc.standardOutput = FileHandle.nullDevice
            proc.standardError = FileHandle.nullDevice
            proc.terminationHandler = { [weak self] _ in
                Task { @MainActor [weak self] in
                    self?.childProcess = nil
                    self?.isRunning = false
                }
            }
            try proc.run()
            childProcess = proc

            for _ in 0..<40 {
                try? await Task.sleep(nanoseconds: 250_000_000)
                if await refreshStatusFromHub() {
                    isTransitioning = false
                    return
                }
                if !proc.isRunning {
                    break
                }
            }
            lastError = "Daemon startup timed out."
        } catch {
            lastError = error.localizedDescription
        }
        isTransitioning = false
    }

    public func stopDaemon(keepTunnelConfig: Bool = true) async {
        isTransitioning = true
        defer { isTransitioning = false }
        _ = try? await adminClient.stopTunnelExtension(keepConfig: keepTunnelConfig)
        if let proc = childProcess, proc.isRunning {
            if let stdinPipe = proc.standardInput as? Pipe {
                stdinPipe.fileHandleForWriting.write(Data("STOP\n".utf8))
                try? stdinPipe.fileHandleForWriting.close()
            }
            for _ in 0..<20 where proc.isRunning {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            if proc.isRunning {
                proc.terminate()
            }
        }
        childProcess = nil
        isRunning = false
        statusResponse = nil
        tunnelState = nil
    }

    public func refreshStatusFromHub() async -> Bool {
        refreshLocalEnvironment()
        do {
            let st = try await adminClient.fetchStatus()
            statusResponse = st
            tunnelState = st.tunnelExtension
            isRunning = true
            lastError = nil
            return true
        } catch {
            isRunning = false
            statusResponse = nil
            tunnelState = nil
            return false
        }
    }

    public func toggleTunnelExtension(enable: Bool) async {
        lastError = nil
        do {
            let resp = enable
                ? try await adminClient.startTunnelExtension()
                : try await adminClient.stopTunnelExtension(keepConfig: false)
            if let pf = resp.preflight {
                preflightInfo = pf
            }
            if let st = resp.tunnelExtension {
                tunnelState = st
            }
            if !resp.ok {
                lastError = resp.preflight?.detail ?? resp.error ?? "Tunnel operation failed."
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    public func releaseAllLocks() async {
        do {
            let resp = try await adminClient.releaseAllLocks()
            if let coord = resp.coordination, let st = statusResponse {
                statusResponse = HubAdminStatusResponse(
                    ok: st.ok,
                    pid: st.pid,
                    version: st.version,
                    accessMode: st.accessMode,
                    coordination: coord,
                    tunnelExtension: st.tunnelExtension
                )
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    public func triggerEmergencyStop() async {
        do {
            let resp = try await adminClient.emergencyStop()
            if let tunnel = resp.tunnelExtension {
                tunnelState = tunnel
            }
            if let st = statusResponse {
                statusResponse = HubAdminStatusResponse(
                    ok: st.ok,
                    pid: st.pid,
                    version: st.version,
                    accessMode: st.accessMode,
                    coordination: resp.coordination ?? st.coordination,
                    tunnelExtension: resp.tunnelExtension ?? st.tunnelExtension
                )
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    public func runMacDoctor() async -> Result<String, Error> {
        let env = PathProber.buildMergedEnvironment()
        let uvx = PathProber.probeExecutable(
            candidates: PathProber.uvxCandidates,
            extraPathEntries: (env["PATH"] ?? "").split(separator: ":").map(String.init),
            binaryName: "uvx"
        )
        guard let plan = PathProber.buildDoctorLaunchPlan(
            uvPath: uvPath,
            projectDir: discoverProjectDirectory(),
            uvxPath: uvx
        ) else {
            return .failure(HubAdminError.runtimeNotFound)
        }

        return await Task.detached(priority: .userInitiated) {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: plan.executablePath)
            proc.arguments = plan.arguments
            proc.environment = env
            if let cwd = plan.workingDirectory {
                proc.currentDirectoryURL = URL(fileURLWithPath: cwd, isDirectory: true)
            }
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            do {
                try proc.run()
                proc.waitUntilExit()
                let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                let combined = (String(data: outData, encoding: .utf8) ?? "")
                    + (String(data: errData, encoding: .utf8) ?? "")
                if proc.terminationStatus != 0 && combined.isEmpty {
                    return .failure(HubAdminError.httpError(Int(proc.terminationStatus), "mac-doctor failed"))
                }
                return .success(combined)
            } catch {
                return .failure(error)
            }
        }.value
    }

    public func shutdownSynchronouslyOnExit() {
        pollTimer?.invalidate()
        pollTimer = nil
        adminClient.stopTunnelSyncOnShutdown(keepConfig: true, timeout: 2.0)
        if let proc = childProcess, proc.isRunning {
            if let stdinPipe = proc.standardInput as? Pipe {
                stdinPipe.fileHandleForWriting.write(Data("STOP\n".utf8))
                try? stdinPipe.fileHandleForWriting.close()
            }
            proc.terminate()
        }
    }

    private func startPolling() {
        pollTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                _ = await self?.refreshStatusFromHub()
            }
        }
    }

    private func installShutdownHooks() {
        powerOffObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.willPowerOffNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.shutdownSynchronouslyOnExit()
            }
        }
        terminateObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.willTerminateNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.shutdownSynchronouslyOnExit()
            }
        }
    }
}
