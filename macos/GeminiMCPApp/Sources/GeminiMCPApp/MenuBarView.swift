import AppKit
import GeminiMCPCore
import SwiftUI

struct MenuBarView: View {
    @ObservedObject var launcher: DaemonLauncher
    @ObservedObject var localization: LocalizationStore

    @State private var transientFeedback: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            headerSection
            Divider()
            serviceSection
            Divider()
            permissionsSection
            Divider()
            tailscaleSection
            Divider()
            coordinationSection
            Divider()
            footerSection
        }
        .padding(14)
        .frame(width: 340)
    }

    private var headerSection: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(localization.string("mac.brand_name"))
                    .font(.headline)
                HStack(spacing: 6) {
                    Circle()
                        .fill(statusColor)
                        .frame(width: 8, height: 8)
                    Text(statusText)
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
            }
            Spacer()
            Picker("", selection: $localization.currentLocale) {
                ForEach(LocalizationStore.supportedLocales) { locale in
                    Text(locale.displayName).tag(locale.code)
                }
            }
            .labelsHidden()
            .frame(width: 112)
        }
    }

    private var serviceSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(localization.string("mac.status.title"))
                    .font(.subheadline.weight(.semibold))
                Spacer()
                if launcher.isManagedDaemon {
                    Button(localization.string("mac.action.stop")) {
                        Task { await launcher.stopDaemon(keepTunnelConfig: true) }
                    }
                    .disabled(launcher.isTransitioning)
                } else if launcher.startupCancellationUnconfirmed {
                    Button(localization.string("mac.tcc.refresh")) {
                        Task { _ = await launcher.refreshStatusFromHub() }
                    }
                    .disabled(launcher.isTransitioning)
                } else if launcher.canCancelStartup {
                    Button(localization.string("mac.action.cancel_startup")) {
                        Task { await launcher.cancelStartup() }
                    }
                } else if launcher.isAwaitingBackend {
                    Button(localization.string("mac.tcc.refresh")) {
                        Task { _ = await launcher.refreshStatusFromHub() }
                    }
                    .disabled(launcher.isTransitioning)
                } else if !launcher.isRunning {
                    Button(localization.string("mac.action.start")) {
                        Task { await launcher.startDaemon() }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!launcher.canRequestStart || !launcher.hasLauncherExecutable)
                }
            }

            if launcher.shutdownUnconfirmed || launcher.emergencyStopPending {
                Text(localization.string("mac.status.shutdown_unconfirmed"))
                    .font(.caption)
                    .foregroundColor(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if launcher.startupCancellationUnconfirmed {
                Text(localization.string("mac.status.startup_cancel_unconfirmed"))
                    .font(.caption)
                    .foregroundColor(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if launcher.isRunning && !launcher.isManagedDaemon {
                Text(localization.string("mac.status.external_read_only"))
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !launcher.isRunning && !launcher.hasLauncherExecutable {
                VStack(alignment: .leading, spacing: 6) {
                    Text(localization.string("mac.uv.missing"))
                        .font(.caption)
                        .foregroundColor(.orange)
                    HStack {
                        Text(PathProber.uvInstallCommand)
                            .font(.system(.caption2, design: .monospaced))
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer()
                        Button(localization.string("mac.uv.copy_install")) {
                            copyToClipboard(PathProber.uvInstallCommand)
                            flashFeedback(localization.string("mac.uv.copied_install"))
                        }
                        .font(.caption)
                    }
                }
                .padding(8)
                .background(Color.orange.opacity(0.1))
                .cornerRadius(6)
            }

            if let err = launcher.lastError, !err.isEmpty {
                Text(err)
                    .font(.caption)
                    .foregroundColor(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var permissionsSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(localization.string("mac.tcc.title"))
                    .font(.subheadline.weight(.semibold))
                Spacer()
                Button(localization.string("mac.tcc.refresh")) {
                    launcher.refreshLocalEnvironment()
                }
                .font(.caption)
            }

            permissionRow(
                label: localization.string("mac.tcc.accessibility"),
                granted: launcher.tccStatus.accessibility,
                action: { TccPermissions.openAccessibilitySettings() }
            )
            permissionRow(
                label: localization.string("mac.tcc.screen_recording"),
                granted: launcher.tccStatus.screenRecording,
                action: { TccPermissions.openScreenRecordingSettings() }
            )
        }
    }

    private func permissionRow(label: String, granted: Bool, action: @escaping () -> Void) -> some View {
        HStack {
            Circle()
                .fill(granted ? Color.green : Color.red)
                .frame(width: 8, height: 8)
            Text(label)
                .font(.caption)
            Spacer()
            Text(localization.string(granted ? "mac.tcc.granted" : "mac.tcc.missing"))
                .font(.caption)
                .foregroundColor(granted ? .green : .orange)
            if !granted {
                Button(localization.string("mac.tcc.open_settings"), action: action)
                    .font(.caption)
            }
        }
    }

    private var tailscaleSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(localization.string("mac.ts.title"))
                    .font(.subheadline.weight(.semibold))
                Spacer()
                Toggle(
                    "",
                    isOn: Binding(
                        get: { launcher.tunnelState?.active ?? false },
                        set: { nextVal in
                            Task { await launcher.toggleTunnelExtension(enable: nextVal) }
                        }
                    )
                )
                .labelsHidden()
                .disabled(!launcher.isManagedDaemon || launcher.isTransitioning || launcher.emergencyStopPending || (launcher.shutdownUnconfirmed && launcher.tunnelState?.active != true))
            }

            if let mcpUrl = launcher.tunnelState?.mcpUrl, !mcpUrl.isEmpty {
                HStack {
                    Text(mcpUrl)
                        .font(.system(.caption2, design: .monospaced))
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer()
                    Button(localization.string("mac.ts.copy_url")) {
                        copyToClipboard(mcpUrl)
                        flashFeedback(localization.string("ts.copied"))
                    }
                    .font(.caption)
                }
            } else if let pf = launcher.preflightInfo, !pf.ok {
                Text(pf.detail)
                    .font(.caption2)
                    .foregroundColor(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text(localization.string(launcher.isRunning ? "ts.status_inactive" : "ts.status_offline"))
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }
        }
    }

    private var coordinationSection: some View {
        let coord = launcher.statusResponse?.coordination
        return VStack(alignment: .leading, spacing: 6) {
            Text(localization.string("mac.coord.title"))
                .font(.subheadline.weight(.semibold))

            HStack {
                Text(localization.string("mac.coord.agents", args: ["\(coord?.onlineCount ?? 0)"]))
                    .font(.caption)
                Spacer()
                Text(localization.string("mac.coord.locks", args: ["\(coord?.lockCount ?? 0)"]))
                    .font(.caption)
            }

            if let holder = coord?.foregroundHolderAgentId {
                Text(localization.string("mac.coord.fg_locked", args: [holder]))
                    .font(.caption2)
                    .foregroundColor(.orange)
            } else {
                Text(localization.string("mac.coord.fg_free"))
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }

            HStack {
                Button(localization.string("mac.coord.release_locks")) {
                    Task { await launcher.releaseAllLocks() }
                }
                .disabled(!launcher.isManagedDaemon)

                Spacer()

                Button(localization.string("mac.action.emergency_stop"), role: .destructive) {
                    Task { await launcher.triggerEmergencyStop() }
                }
                .disabled(!launcher.isManagedDaemon || launcher.emergencyStopPending)
            }
            .font(.caption)
        }
    }

    private var footerSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let feedback = transientFeedback {
                Text(feedback)
                    .font(.caption2)
                    .foregroundColor(.green)
            }

            HStack {
                Button(localization.string("mac.doctor.run")) {
                    Task {
                        let result = await launcher.runMacDoctor()
                        switch result {
                        case .success(let output):
                            copyToClipboard(output)
                            flashFeedback(localization.string("mac.doctor.copied"))
                        case .failure(let err):
                            flashFeedback(localization.string("mac.doctor.failed", args: [err.localizedDescription]))
                        }
                    }
                }
                .font(.caption)

                Spacer()

                Button(localization.string("mac.action.quit")) {
                    if launcher.quitNeedsWarning {
                        let warning = NSAlert()
                        warning.alertStyle = .warning
                        warning.messageText = localization.string("mac.status.shutdown_unconfirmed")
                        warning.addButton(withTitle: localization.string("mac.action.quit"))
                        warning.addButton(withTitle: localization.string("bar.pick_cancel"))
                        guard warning.runModal() == .alertFirstButtonReturn else { return }
                    }
                    launcher.shutdownSynchronouslyOnExit()
                    NSApplication.shared.terminate(nil)
                }
                .font(.caption)
            }
        }
    }

    private var statusColor: Color {
        if launcher.shutdownUnconfirmed || launcher.emergencyStopPending || (launcher.startupCancellationUnconfirmed && !launcher.isRunning) { return .yellow }
        if launcher.isTransitioning || launcher.isAwaitingBackend {
            return .yellow
        }
        return launcher.isRunning ? .green : .gray
    }

    private var statusText: String {
        if launcher.shutdownUnconfirmed || launcher.emergencyStopPending {
            return localization.string("mac.status.shutdown_unknown")
        }
        if launcher.startupCancellationUnconfirmed && !launcher.isRunning {
            return localization.string("mac.status.startup_cancel_unknown")
        }
        if launcher.isTransitioning || launcher.isAwaitingBackend {
            return localization.string("mac.status.starting")
        }
        if launcher.isRunning, let port = launcher.adminClient.readRuntimeDescriptor()?.port {
            return localization.string("mac.status.running", args: ["\(port)"])
        }
        // A missing response is not evidence that the service exited.
        return localization.string("mac.status.unknown")
    }

    private func copyToClipboard(_ value: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(value, forType: .string)
    }

    private func flashFeedback(_ text: String) {
        transientFeedback = text
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            if transientFeedback == text {
                transientFeedback = nil
            }
        }
    }
}
