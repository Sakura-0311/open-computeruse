import AppKit
import GeminiMCPCore
import SwiftUI

final class AppLifecycleDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }
}

@main
struct GeminiMCPMenuBarApp: App {
    @NSApplicationDelegateAdaptor(AppLifecycleDelegate.self) private var delegate
    @StateObject private var launcher = DaemonLauncher()
    @StateObject private var localization = LocalizationStore()

    var body: some Scene {
        MenuBarExtra(localization.string("mac.brand_name"), systemImage: launcher.isRunning ? "bolt.fill" : "bolt.slash") {
            MenuBarView(launcher: launcher, localization: localization)
        }
        .menuBarExtraStyle(.window)
    }
}
