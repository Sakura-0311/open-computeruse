import AppKit
import Foundation
import Darwin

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

struct UVLaunchers {
    let uv: String?
    let uvx: String?
    var isAvailable: Bool { uv != nil || uvx != nil }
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

    static func probeUVLaunchers(
        environment: [String: String],
        homeDirectory: String = NSHomeDirectory(),
        isExecutable: (String) -> Bool = { FileManager.default.isExecutableFile(atPath: $0) }
    ) -> UVLaunchers {
        let pathDirs = (environment["PATH"] ?? "").split(separator: ":").map(String.init)
        return UVLaunchers(
            uv: probeUV(environment: environment, homeDirectory: homeDirectory, isExecutable: isExecutable),
            uvx: probeExecutable(candidates: uvxCandidates, extraPathEntries: pathDirs,
                                 binaryName: "uvx", homeDirectory: homeDirectory, isExecutable: isExecutable)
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

    public static func projectVersionMatches(_ projectDir: URL, _ version: String) -> Bool {
        guard let text = try? String(contentsOf: projectDir.appendingPathComponent("pyproject.toml"), encoding: .utf8) else { return false }
        return text.split(separator: "\n").contains { line in
            let parts = line.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            return parts.count == 2 && parts[0] == "version" && parts[1] == "\"" + version + "\""
        } && text.contains("name = \"open-computeruse\"")
    }

    public static func buildDaemonLaunchPlan(
        uvPath: String?,
        projectDir: URL?,
        uvxPath: String? = nil,
        expectedVersion: String,
        projectVersionMatches: (URL, String) -> Bool = PathProber.projectVersionMatches,
        fileExists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }
    ) -> DaemonLaunchPlan? {
        buildLaunchPlan(uvPath: uvPath, projectDir: projectDir, uvxPath: uvxPath,
                        expectedVersion: expectedVersion, backendArguments: ["--stop-on-stdin"],
                        projectVersionMatches: projectVersionMatches, fileExists: fileExists)
    }

    private static func buildLaunchPlan(
        uvPath: String?,
        projectDir: URL?,
        uvxPath: String?,
        expectedVersion: String,
        backendArguments: [String],
        projectVersionMatches: (URL, String) -> Bool,
        fileExists: (String) -> Bool
    ) -> DaemonLaunchPlan? {
        guard expectedVersion.range(of: "^[0-9]+\\.[0-9]+\\.[0-9]+$", options: .regularExpression) != nil else { return nil }
        let pinned = "open-computeruse==" + expectedVersion
        if let projectDir {
            let pyproject = projectDir.appendingPathComponent("pyproject.toml").path
            if fileExists(pyproject), projectVersionMatches(projectDir, expectedVersion), let uvPath {
                return DaemonLaunchPlan(
                    executablePath: uvPath,
                    arguments: ["--directory", projectDir.path, "run", "python", "-m", "open_computeruse"] + backendArguments,
                    workingDirectory: projectDir.path
                )
            }
        }
        if let uvxPath {
            return DaemonLaunchPlan(
                executablePath: uvxPath,
                arguments: ["--from", pinned, "open-computeruse"] + backendArguments,
                workingDirectory: nil
            )
        }
        if let uvPath {
            return DaemonLaunchPlan(
                executablePath: uvPath,
                arguments: ["tool", "run", "--from", pinned, "open-computeruse"] + backendArguments,
                workingDirectory: nil
            )
        }
        return nil
    }

    public static func buildDoctorLaunchPlan(
        uvPath: String?,
        projectDir: URL?,
        uvxPath: String? = nil,
        expectedVersion: String,
        projectVersionMatches: (URL, String) -> Bool = PathProber.projectVersionMatches,
        fileExists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }
    ) -> DaemonLaunchPlan? {
        buildLaunchPlan(uvPath: uvPath, projectDir: projectDir, uvxPath: uvxPath,
                        expectedVersion: expectedVersion, backendArguments: ["--mac-doctor"],
                        projectVersionMatches: projectVersionMatches, fileExists: fileExists)
    }
}

// uv/uvx may start Python as a child instead of replacing the launcher.
enum HubProcessOwnership {
    static func owns(hubPID: Int?, launchPID: Int?, parent: (Int) -> Int?) -> Bool {
        guard let hubPID, let launchPID, hubPID > 1, launchPID > 1 else { return false }
        var cursor = hubPID
        var visited = Set<Int>()
        for _ in 0..<32 {
            guard cursor > 1, visited.insert(cursor).inserted else { return false }
            if cursor == launchPID { return true }
            guard let next = parent(cursor) else { return false }
            cursor = next
        }
        return false
    }

    static func parentPID(_ pid: Int) -> Int? {
        guard let processID = pid_t(exactly: pid) else { return nil }
        var query = [CTL_KERN, KERN_PROC, KERN_PROC_PID, processID]
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        let count = u_int(query.count)
        guard sysctl(&query, count, &info, &size, nil, 0) == 0,
              size == MemoryLayout<kinfo_proc>.stride else { return nil }
        return Int(info.kp_eproc.e_ppid)
    }
}

enum StartupCancellationTarget: Equatable {
    case observe, stopManaged, stopLauncher

    static func choose<Launch: AnyObject>(_ launch: Launch, current: Launch?,
                                         running: Bool, waiting: Bool, managed: Bool) -> Self {
        guard current === launch, running else { return .observe }
        if managed { return .stopManaged }
        return waiting ? .stopLauncher : .observe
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
    @Published public private(set) var hasLauncherExecutable: Bool = false
    @Published public private(set) var tailscalePath: String?
    @Published public private(set) var lastError: String?

    public let adminClient: HubAdminClient
    private let expectedVersion: String = (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? ""
    private var hubVersionMismatch = false
    @Published private var childProcess: Process?
    public var isAwaitingBackend: Bool { !isRunning && childProcess != nil && !hubVersionMismatch }
    @Published private var launchWasReady = false
    @Published public private(set) var startupCancellationUnconfirmed = false
    @Published public private(set) var shutdownUnconfirmed = false
    @Published public private(set) var emergencyStopPending = false
    public var quitNeedsWarning: Bool {
        shutdownUnconfirmed || emergencyStopPending || startupCancellationUnconfirmed || childProcess != nil
    }
    public var canCancelStartup: Bool {
        !isTransitioning && !startupCancellationUnconfirmed && isWaitingForFirstBackend && childProcess?.isRunning == true
    }
    private var isWaitingForFirstBackend: Bool { isAwaitingBackend && !launchWasReady }
    public var canRequestStart: Bool {
        !isRunning && !isTransitioning && childProcess == nil && !hubVersionMismatch && !startupCancellationUnconfirmed && !shutdownUnconfirmed && !emergencyStopPending
    }

    public var isManagedDaemon: Bool {
        guard isRunning, !hubVersionMismatch, let childProcess, childProcess.isRunning else { return false }
        return HubProcessOwnership.owns(hubPID: statusResponse?.pid,
                                        launchPID: Int(childProcess.processIdentifier),
                                        parent: HubProcessOwnership.parentPID)
    }

    private func managedRuntime() -> HubRuntimeDescriptor? {
        guard isManagedDaemon, let runtime = adminClient.readRuntimeDescriptor(),
              runtime.pid == statusResponse?.pid, runtime.version == expectedVersion else { return nil }
        return runtime
    }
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
        hasLauncherExecutable = PathProber.probeUVLaunchers(environment: env).isAvailable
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
        guard canRequestStart else { return }
        // Reserve the launch before any suspension. Only termination releases
        // the spawned process, even after a slow start.
        isTransitioning = true
        var ownsTransition = true
        defer { if ownsTransition { isTransitioning = false } }
        if await refreshStatusFromHub() || hubVersionMismatch || shutdownUnconfirmed || emergencyStopPending {
            return
        }
        let env = PathProber.buildMergedEnvironment()
        let launchers = PathProber.probeUVLaunchers(environment: env)
        hasLauncherExecutable = launchers.isAvailable
        guard let plan = PathProber.buildDaemonLaunchPlan(
            uvPath: launchers.uv,
            projectDir: discoverProjectDirectory(),
            uvxPath: launchers.uvx,
            expectedVersion: expectedVersion
        ) else {
            lastError = "uv or exact application version is unavailable."
            return
        }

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
            proc.terminationHandler = { [weak self] terminated in
                Task { @MainActor [weak self] in
                    guard let self, self.childProcess === terminated else { return }
                    self.childProcess = nil
                    _ = await self.refreshStatusFromHub()
                }
            }
            try proc.run()
            launchWasReady = false
            childProcess = proc
            ownsTransition = false
            isTransitioning = false

            for _ in 0..<40 {
                try? await Task.sleep(nanoseconds: 250_000_000)
                guard childProcess === proc, !isTransitioning, !startupCancellationUnconfirmed else { return }
                if await refreshStatusFromHub() { return }
                guard childProcess === proc, !isTransitioning, !startupCancellationUnconfirmed else { return }
                if hubVersionMismatch || !proc.isRunning {
                    break
                }
            }
            if !hubVersionMismatch && !proc.isRunning { lastError = "Daemon exited before it was ready." }
            // Continued periodic/manual polling handles a still starting process.
        } catch {
            lastError = error.localizedDescription
        }
    }

    public func stopDaemon(keepTunnelConfig: Bool = true) async {
        guard !isTransitioning, let runtime = managedRuntime(), let proc = childProcess else { return }
        isTransitioning = true
        defer { isTransitioning = false }
        await stopManagedDaemon(proc, runtime: runtime, keepTunnelConfig: keepTunnelConfig)
    }

    private func stopManagedDaemon(_ proc: Process, runtime: HubRuntimeDescriptor, keepTunnelConfig: Bool) async {
        // Neither launcher exit nor a tunnel-stop response proves durable
        // shutdown. Keep the warning sticky for this app session.
        shutdownUnconfirmed = true
        _ = try? await adminClient.stopTunnelExtension(keepConfig: keepTunnelConfig, runtime: runtime)
        if childProcess === proc && proc.isRunning {
            requestPrivateStop(proc)
            // Python allows 8s for graceful shutdown after receiving STOP.
            for _ in 0..<100 where proc.isRunning {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            if proc.isRunning { proc.terminate() }
        }
        _ = await refreshStatusFromHub()
    }

    public func cancelStartup() async {
        guard canCancelStartup, let proc = childProcess else { return }
        isTransitioning = true
        defer { isTransitioning = false }

        func target() -> StartupCancellationTarget {
            StartupCancellationTarget.choose(proc, current: childProcess, running: proc.isRunning,
                                             waiting: isWaitingForFirstBackend, managed: managedRuntime() != nil)
        }
        if await refreshStatusFromHub(), target() == .stopManaged, let runtime = managedRuntime() {
            await stopManagedDaemon(proc, runtime: runtime, keepTunnelConfig: true)
            return
        }
        guard target() == .stopLauncher else { return }

        // No verified child runtime yet. Request STOP on this exact Process's
        // own stdin, never via a PID, discovered child or foreign hub.
        startupCancellationUnconfirmed = true
        requestPrivateStop(proc)
        for _ in 0..<25 {
            guard childProcess === proc, proc.isRunning else { break }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        _ = await refreshStatusFromHub()
        if target() == .stopManaged, let runtime = managedRuntime() {
            await stopManagedDaemon(proc, runtime: runtime, keepTunnelConfig: true)
        } else if target() == .stopLauncher {
            proc.terminate()
        }
        // uv/uvx exit alone cannot establish that its possible child daemon
        // also exited. Retain the read-only watch and restart block.
    }

    private func requestPrivateStop(_ proc: Process) {
        if let pipe = proc.standardInput as? Pipe {
            try? pipe.fileHandleForWriting.write(contentsOf: Data("STOP\n".utf8))
            try? pipe.fileHandleForWriting.close()
        }
    }

    public func refreshStatusFromHub() async -> Bool {
        refreshLocalEnvironment()
        do {
            let st = try await adminClient.fetchStatus()
            guard st.ok else {
                throw HubAdminError.invalidResponse
            }
            guard st.version == expectedVersion && !expectedVersion.isEmpty else {
                hubVersionMismatch = true
                isRunning = false
                statusResponse = nil
                tunnelState = nil
                lastError = "A different OCU backend version is running. Stop it locally and restart this app."
                return false
            }
            hubVersionMismatch = false
            statusResponse = st
            tunnelState = st.tunnelExtension
            isRunning = true
            if isManagedDaemon && !launchWasReady { launchWasReady = true }
            lastError = nil
            return true
        } catch {
            hubVersionMismatch = false
            isRunning = false
            statusResponse = nil
            tunnelState = nil
            return false
        }
    }

    public func toggleTunnelExtension(enable: Bool) async {
        guard !enable || (!shutdownUnconfirmed && !emergencyStopPending) else { return }
        guard let runtime = managedRuntime() else { return }
        lastError = nil
        do {
            let resp = enable
                ? try await adminClient.startTunnelExtension(runtime: runtime)
                : try await adminClient.stopTunnelExtension(keepConfig: false, runtime: runtime)
            guard managedRuntime() == runtime else { return }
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
        guard let runtime = managedRuntime() else { return }
        do {
            let resp = try await adminClient.releaseAllLocks(runtime: runtime)
            guard managedRuntime() == runtime else { return }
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
        guard !emergencyStopPending else { return }
        // A failed target lookup must not silently acknowledge the stop. The
        // warning is session-sticky, even if a later status poll succeeds.
        guard let runtime = managedRuntime() else {
            shutdownUnconfirmed = true
            return
        }
        emergencyStopPending = true
        defer { emergencyStopPending = false }
        do {
            let resp = try await adminClient.emergencyStop(runtime: runtime)
            guard managedRuntime() == runtime, resp.confirmsDurableStop else {
                shutdownUnconfirmed = true
                return
            }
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
            shutdownUnconfirmed = true
            lastError = error.localizedDescription
        }
    }

    public func runMacDoctor() async -> Result<String, Error> {
        let env = PathProber.buildMergedEnvironment()
        let launchers = PathProber.probeUVLaunchers(environment: env)
        hasLauncherExecutable = launchers.isAvailable
        guard let plan = PathProber.buildDoctorLaunchPlan(
            uvPath: launchers.uv,
            projectDir: discoverProjectDirectory(),
            uvxPath: launchers.uvx,
            expectedVersion: expectedVersion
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
        if let runtime = managedRuntime() {
            adminClient.stopTunnelSyncOnShutdown(keepConfig: true, timeout: 2.0, runtime: runtime)
        }
        if let proc = childProcess, proc.isRunning {
            requestPrivateStop(proc)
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
