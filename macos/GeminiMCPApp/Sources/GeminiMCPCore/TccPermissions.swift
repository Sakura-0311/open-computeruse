import AppKit
import ApplicationServices
import CoreGraphics
import Foundation

public struct TccStatus: Equatable, Sendable {
    public let accessibility: Bool
    public let screenRecording: Bool

    public var allGranted: Bool {
        accessibility && screenRecording
    }

    public init(accessibility: Bool, screenRecording: Bool) {
        self.accessibility = accessibility
        self.screenRecording = screenRecording
    }
}

public enum TccPermissions {
    public static let accessibilitySettingsURL =
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    public static let screenRecordingSettingsURL =
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"

    public static func currentStatus() -> TccStatus {
        let ax = AXIsProcessTrusted()
        let sc = CGPreflightScreenCaptureAccess()
        return TccStatus(accessibility: ax, screenRecording: sc)
    }

    @discardableResult
    public static func openSystemSettings(_ deepLink: String) -> Bool {
        guard let url = URL(string: deepLink) else {
            return false
        }
        return NSWorkspace.shared.open(url)
    }

    @discardableResult
    public static func openAccessibilitySettings() -> Bool {
        openSystemSettings(accessibilitySettingsURL)
    }

    @discardableResult
    public static func openScreenRecordingSettings() -> Bool {
        openSystemSettings(screenRecordingSettingsURL)
    }
}
