#if canImport(UIKit)
import Foundation
import UIKit

/// Collects the reviewed device fields — and nothing adjacent to them.
///
/// Read this file as the enforcement point for the privacy claim. There is no call here to
/// `identifierForVendor`, `ASIdentifierManager`, `CTTelephonyNetworkInfo` (carrier, SIM),
/// `CNCopyCurrentNetworkInfo` (SSID), CoreBluetooth, CoreLocation, or any keychain-derived
/// hardware identifier. The SDK declares no usage descriptions, so most of those would prompt or
/// fail anyway; the point is that they are not attempted.
///
/// Screen size is the one field detection genuinely cannot work without: every spatial threshold is
/// expressed in screen diagonals, so without the diagonal the spatial signals report UNAVAILABLE
/// rather than guess. It is read in **points**, matching the unit `UITouch.location(in:)` reports,
/// so u-space is internally consistent.
final class UIKitDeviceInfoProvider: DeviceInfoProviding, @unchecked Sendable {

    private let lock = NSLock()
    private var cached: DeviceInfo?

    init() {}

    func deviceInfo() -> DeviceInfo {
        lock.lock()
        if let cached {
            lock.unlock()
            return cached
        }
        lock.unlock()

        let built = build()

        lock.lock()
        cached = built
        lock.unlock()
        return built
    }

    /// Called on a trait-collection change, where screen dimensions can genuinely differ.
    func invalidate() {
        lock.lock(); cached = nil; lock.unlock()
    }

    func screenSize() -> (width: Int, height: Int)? {
        let info = deviceInfo()
        guard let w = info.screenWidth, let h = info.screenHeight, w > 0, h > 0 else { return nil }
        return (w, h)
    }

    private func build() -> DeviceInfo {
        let screen = readScreen()
        let bundle = Bundle.main
        return DeviceInfo(
            platform: "ios",
            manufacturer: "Apple",
            // `utsname.machine` — the model *identifier* ("iPhone14,3"), which is shared by every
            // unit of that model. Not a serial number, and there is no API here that returns one.
            model: machineIdentifier(),
            osVersion: readSystemVersion(),
            appVersion: bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
            appBuild: bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String,
            sdkVersion: TouchGuardConfig.sdkVersion,
            screenWidth: screen?.width,
            screenHeight: screen?.height,
            screenDensity: screen?.scale,
            refreshRate: screen?.refreshRate,
            locale: Locale.current.identifier,
            timezone: TimeZone.current.identifier,
            deviceClass: readDeviceClass(),
            isEmulator: isSimulator
        )
    }

    /// The simulator is recorded as **context only**. It never contributes to the automation score,
    /// and that is a product decision rather than a technical limitation: developers, QA engineers
    /// and anyone running an app under Xcode legitimately do so in a simulator. Flagging them would
    /// be a false positive by construction — and it is a compile-time constant, so an attacker
    /// building their own binary simply does not have it set.
    private var isSimulator: Bool {
        #if targetEnvironment(simulator)
        return true
        #else
        return false
        #endif
    }

    private func machineIdentifier() -> String? {
        #if targetEnvironment(simulator)
        // On a simulator `utsname.machine` is the *host* Mac's architecture ("arm64"), which says
        // nothing about the simulated device. The env var is the simulated model.
        if let simulated = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] {
            return simulated
        }
        #endif
        var system = utsname()
        guard uname(&system) == 0 else { return nil }
        let machine = withUnsafeBytes(of: &system.machine) { raw -> String? in
            guard let base = raw.baseAddress else { return nil }
            return String(cString: base.assumingMemoryBound(to: CChar.self))
        }
        guard let machine, !machine.isEmpty else { return nil }
        return machine
    }

    private struct ScreenFacts {
        let width: Int
        let height: Int
        let scale: Double
        let refreshRate: Double?
    }

    /// Points, from the screen rather than from a view: a view's bounds shrink for a split-screen
    /// or Slide Over presentation, and the thresholds are calibrated against the physical display.
    private func readScreen() -> ScreenFacts? {
        MainActor.runSync {
            let screen: UIScreen? = {
                #if os(iOS)
                if #available(iOS 13.0, *) {
                    let fromScene = UIApplication.shared.connectedScenes
                        .compactMap { $0 as? UIWindowScene }
                        .first?.screen
                    if let fromScene { return fromScene }
                }
                #endif
                return UIScreen.main
            }()
            guard let screen else { return nil }
            let bounds = screen.bounds
            let w = Int(bounds.width.rounded())
            let h = Int(bounds.height.rounded())
            guard w > 0, h > 0 else { return nil }
            let rate = screen.maximumFramesPerSecond > 0
                ? Double(screen.maximumFramesPerSecond)
                : nil
            return ScreenFacts(width: w, height: h, scale: Double(screen.scale), refreshRate: rate)
        }
    }

    private func readSystemVersion() -> String? {
        MainActor.runSync { UIDevice.current.systemVersion }
    }

    private func readDeviceClass() -> String? {
        MainActor.runSync {
            switch UIDevice.current.userInterfaceIdiom {
            case .phone: return "phone"
            case .pad: return "tablet"
            case .tv: return "tv"
            case .carPlay: return "car"
            case .mac: return "desktop"
            default: return nil
            }
        }
    }
}
#endif
