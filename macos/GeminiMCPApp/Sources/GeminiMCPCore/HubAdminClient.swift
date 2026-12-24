import Foundation

public struct HubRuntimeDescriptor: Codable, Equatable, Sendable {
    public let server: String?
    public let version: String?
    public let pid: Int?
    public let host: String?
    public let port: Int
    public let url: String?
    public let adminUrl: String?
    public let localToken: String
    public let accessMode: String?

    enum CodingKeys: String, CodingKey {
        case server
        case version
        case pid
        case host
        case port
        case url
        case adminUrl = "admin_url"
        case localToken = "local_token"
        case accessMode = "access_mode"
    }
}

public struct HubActiveLock: Codable, Equatable, Sendable {
    public let resource: String?
    public let lockKind: String?
    public let holderAgentId: String?
    public let isImplicit: Bool?

    enum CodingKeys: String, CodingKey {
        case resource
        case lockKind = "lock_kind"
        case holderAgentId = "holder_agent_id"
        case isImplicit = "implicit"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        resource = try c.decodeIfPresent(String.self, forKey: .resource)
        lockKind = try c.decodeIfPresent(String.self, forKey: .lockKind)
        holderAgentId = try c.decodeIfPresent(String.self, forKey: .holderAgentId)
        isImplicit = try c.decodeIfPresent(Bool.self, forKey: .isImplicit)
    }
}

public struct HubOnlineAgent: Codable, Equatable, Sendable {
    public let agentId: String
    public let clientType: String?
    public let workspace: String?

    enum CodingKeys: String, CodingKey {
        case agentId = "agent_id"
        case clientType = "client_type"
        case workspace
    }
}

public struct HubCoordinationSummary: Codable, Equatable, Sendable {
    public let onlineCount: Int
    public let onlineAgents: [HubOnlineAgent]
    public let lockCount: Int
    public let activeLocks: [HubActiveLock]
    public let activeTasks: Int
    public let runningDispatches: Int
    public let emergencyStopped: Bool

    enum CodingKeys: String, CodingKey {
        case onlineCount = "online_count"
        case onlineAgents = "online_agents"
        case lockCount = "lock_count"
        case activeLocks = "active_locks"
        case activeTasks = "active_tasks"
        case runningDispatches = "running_dispatches"
        case emergencyStopped = "emergency_stopped"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        onlineCount = try c.decodeIfPresent(Int.self, forKey: .onlineCount) ?? 0
        onlineAgents = try c.decodeIfPresent([HubOnlineAgent].self, forKey: .onlineAgents) ?? []
        lockCount = try c.decodeIfPresent(Int.self, forKey: .lockCount) ?? 0
        activeLocks = try c.decodeIfPresent([HubActiveLock].self, forKey: .activeLocks) ?? []
        activeTasks = try c.decodeIfPresent(Int.self, forKey: .activeTasks) ?? 0
        runningDispatches = try c.decodeIfPresent(Int.self, forKey: .runningDispatches) ?? 0
        emergencyStopped = try c.decodeIfPresent(Bool.self, forKey: .emergencyStopped) ?? false
    }

    public var foregroundHolderAgentId: String? {
        activeLocks.first(where: { $0.resource == "foreground_input" || $0.lockKind == "foreground_input" })?.holderAgentId
    }
}

public struct TunnelExtensionState: Codable, Equatable, Sendable {
    public let mode: String
    public let active: Bool
    public let publicUrl: String?
    public let mcpUrl: String?
    public let funnelRunning: Bool

    enum CodingKeys: String, CodingKey {
        case mode
        case active
        case publicUrl = "public_url"
        case mcpUrl = "mcp_url"
        case funnelRunning = "funnel_running"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mode = try c.decodeIfPresent(String.self, forKey: .mode) ?? "standard"
        active = try c.decodeIfPresent(Bool.self, forKey: .active) ?? false
        publicUrl = try c.decodeIfPresent(String.self, forKey: .publicUrl)
        mcpUrl = try c.decodeIfPresent(String.self, forKey: .mcpUrl)
        funnelRunning = try c.decodeIfPresent(Bool.self, forKey: .funnelRunning) ?? false
    }
}

public struct TailscalePreflightInfo: Codable, Equatable, Sendable {
    public let ok: Bool
    public let code: String
    public let detail: String
    public let dnsName: String?
    public let publicBaseUrl: String?
    public let mcpUrl: String?

    enum CodingKeys: String, CodingKey {
        case ok
        case code
        case detail
        case dnsName = "dns_name"
        case publicBaseUrl = "public_base_url"
        case mcpUrl = "mcp_url"
    }
}

public struct HubAdminStatusResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let pid: Int?
    public let version: String?
    public let accessMode: String?
    public let coordination: HubCoordinationSummary?
    public let tunnelExtension: TunnelExtensionState?

    enum CodingKeys: String, CodingKey {
        case ok
        case pid
        case version
        case accessMode = "access_mode"
        case coordination
        case tunnelExtension = "tunnel_extension"
    }
}

public struct TunnelExtensionActionResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let error: String?
    public let preflight: TailscalePreflightInfo?
    public let tunnelExtension: TunnelExtensionState?

    enum CodingKeys: String, CodingKey {
        case ok
        case error
        case preflight
        case tunnelExtension = "tunnel_extension"
    }
}

public struct ReleaseLocksResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let released: Int
    public let coordination: HubCoordinationSummary?
}

public struct EmergencyStopResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let emergencyStopped: Bool
    public let localStopped: Bool?
    public let durableConfirmed: Bool?
    public let durableOutcomes: [String: String]?
    public let localStopHandlersCompleted: Bool?
    public let restartSafe: Bool?
    public let retryStopBeforeRestart: Bool?
    public let inProgress: Bool?
    public let auditConfirmed: Bool?
    public let released: Int
    public let canceled: Int
    public let coordination: HubCoordinationSummary?
    public let tunnelExtension: TunnelExtensionState?

    // Older or incomplete receipts are not proof of durable stop.
    var confirmsDurableStop: Bool {
        guard let durableOutcomes, durableOutcomes["oauth_revoke"] != nil,
              durableOutcomes["remote_close"] != nil,
              durableOutcomes.values.allSatisfy({ $0 == "confirmed" || $0 == "not_required" }) else { return false }
        return ok && emergencyStopped && localStopped == true && durableConfirmed == true && localStopHandlersCompleted == true
            && restartSafe == true && retryStopBeforeRestart == false
            && inProgress == false && auditConfirmed == true
    }

    enum CodingKeys: String, CodingKey {
        case ok
        case emergencyStopped = "emergency_stopped"
        case localStopped = "local_stopped"
        case durableConfirmed = "durable_confirmed"
        case durableOutcomes = "durable_outcomes"
        case localStopHandlersCompleted = "local_stop_handlers_completed"
        case restartSafe = "restart_safe"
        case retryStopBeforeRestart = "retry_stop_before_restart"
        case inProgress = "in_progress"
        case auditConfirmed = "audit_confirmed"
        case released
        case canceled
        case coordination
        case tunnelExtension = "tunnel_extension"
    }
}

public enum HubAdminError: Error, LocalizedError {
    case runtimeNotFound
    case invalidResponse
    case httpError(Int, String?)

    public var errorDescription: String? {
        switch self {
        case .runtimeNotFound:
            return "Hub runtime descriptor not found."
        case .invalidResponse:
            return "Invalid HTTP response from local hub."
        case .httpError(let code, let detail):
            return "Hub admin HTTP \(code)\(detail.map { ": \($0)" } ?? "")"
        }
    }
}

public final class HubAdminClient: Sendable {
    private let stateDirOverride: URL?
    private let session: URLSession

    public init(stateDirOverride: URL? = nil, timeoutSeconds: TimeInterval = 5.0) {
        self.stateDirOverride = stateDirOverride
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = timeoutSeconds
        config.timeoutIntervalForResource = timeoutSeconds + 2.0
        self.session = URLSession(configuration: config)
    }

    public static func defaultStateDir(environment: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        if let override = environment["GEMINI_MCP_STATE_DIR"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !override.isEmpty {
            return URL(fileURLWithPath: (override as NSString).expandingTildeInPath, isDirectory: true)
        }
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
                .appendingPathComponent("Library/Application Support", isDirectory: true)
        let fm = FileManager.default
        let canonical = appSupport.appendingPathComponent("OpenComputerUse", isDirectory: true)
        // Read the previous profile until the daemon has migrated its state.
        let legacy = appSupport.appendingPathComponent("GeminiComputerUseMCP", isDirectory: true)
        if fm.fileExists(atPath: canonical.appendingPathComponent("hub-runtime.json").path) || fm.fileExists(atPath: canonical.path) {
            return canonical
        }
        if fm.fileExists(atPath: legacy.path) {
            return legacy
        }
        return canonical
    }

    public func runtimeDescriptorURL() -> URL {
        let dir = stateDirOverride ?? Self.defaultStateDir()
        return dir.appendingPathComponent("hub-runtime.json")
    }

    public func readRuntimeDescriptor() -> HubRuntimeDescriptor? {
        let url = runtimeDescriptorURL()
        guard let data = try? Data(contentsOf: url) else {
            return nil
        }
        return try? JSONDecoder().decode(HubRuntimeDescriptor.self, from: data)
    }

    public func fetchStatus() async throws -> HubAdminStatusResponse {
        try await requestJSON(method: "GET", path: "/_hub/admin/status")
    }

    public func fetchTunnelStatus() async throws -> TunnelExtensionActionResponse {
        try await requestJSON(method: "GET", path: "/_hub/admin/tunnel-extension/status")
    }

    public func preflightTunnelExtension() async throws -> TunnelExtensionActionResponse {
        try await requestJSON(method: "GET", path: "/_hub/admin/tunnel-extension/preflight")
    }

    public func startTunnelExtension(runtime: HubRuntimeDescriptor? = nil) async throws -> TunnelExtensionActionResponse {
        try await requestJSON(method: "POST", path: "/_hub/admin/tunnel-extension/start", runtime: runtime)
    }

    public func stopTunnelExtension(keepConfig: Bool = false, runtime: HubRuntimeDescriptor? = nil) async throws -> TunnelExtensionActionResponse {
        let suffix = keepConfig ? "?keep_config=1" : ""
        return try await requestJSON(method: "POST", path: "/_hub/admin/tunnel-extension/stop\(suffix)", runtime: runtime)
    }

    public func releaseAllLocks(runtime: HubRuntimeDescriptor? = nil) async throws -> ReleaseLocksResponse {
        try await requestJSON(method: "POST", path: "/_hub/admin/release-all-locks", runtime: runtime)
    }

    public func emergencyStop(runtime: HubRuntimeDescriptor? = nil) async throws -> EmergencyStopResponse {
        try await requestJSON(method: "POST", path: "/_hub/admin/emergency-stop", runtime: runtime, allowErrorPayload: false)
    }

    public func stopTunnelSyncOnShutdown(keepConfig: Bool = true, timeout: TimeInterval = 2.0, runtime pinnedRuntime: HubRuntimeDescriptor? = nil) {
        guard let runtime = pinnedRuntime ?? readRuntimeDescriptor(),
              let req = buildRequest(runtime: runtime, method: "POST", path: "/_hub/admin/tunnel-extension/stop\(keepConfig ? "?keep_config=1" : "")") else {
            return
        }
        let sem = DispatchSemaphore(value: 0)
        let task = session.dataTask(with: req) { _, _, _ in
            sem.signal()
        }
        task.resume()
        _ = sem.wait(timeout: .now() + timeout)
    }

    private func buildRequest(runtime: HubRuntimeDescriptor, method: String, path: String) -> URLRequest? {
        guard runtime.port > 0, !runtime.localToken.isEmpty else {
            return nil
        }
        let urlString = "http://127.0.0.1:\(runtime.port)\(path)"
        guard let url = URL(string: urlString) else {
            return nil
        }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("Bearer \(runtime.localToken)", forHTTPHeaderField: "Authorization")
        request.setValue("127.0.0.1:\(runtime.port)", forHTTPHeaderField: "Host")
        return request
    }

    private func requestJSON<T: Decodable>(method: String, path: String, runtime pinnedRuntime: HubRuntimeDescriptor? = nil, allowErrorPayload: Bool = true) async throws -> T {
        guard let runtime = pinnedRuntime ?? readRuntimeDescriptor(),
              let request = buildRequest(runtime: runtime, method: method, path: path) else {
            throw HubAdminError.runtimeNotFound
        }
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw HubAdminError.invalidResponse
        }
        if !(200...299).contains(http.statusCode) {
            if allowErrorPayload, let decoded = try? JSONDecoder().decode(T.self, from: data),
               http.statusCode == 400 || http.statusCode == 500 {
                return decoded
            }
            let rawText = String(data: data, encoding: .utf8)
            throw HubAdminError.httpError(http.statusCode, rawText)
        }
        return try JSONDecoder().decode(T.self, from: data)
    }
}
