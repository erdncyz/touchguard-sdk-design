import XCTest

/// The same injection patterns as `MeasureUITests`, aimed at an app this bundle does not own.
///
/// The point is to measure a *host* integration on real hardware: an app that ships the SDK reports
/// its own verdict, so the numbers here come out of the host's telemetry rather than out of the
/// example app's on-screen trace. `XCUIApplication(bundleIdentifier:)` drives any app installed on
/// the device, which is exactly what an Appium suite pointed at a production build does.
///
/// Configured entirely by environment, because the target app is not known at compile time:
///
///   TG_TARGET_BUNDLE_ID   required, e.g. com.example.app
///   TG_TAP_COUNT          taps to inject (default 14)
///   TG_TAP_X0 / TG_TAP_X1 normalized x band the taps walk across (default 0.10 … 0.90)
///   TG_TAP_Y              normalized y for every tap (default 0.06 — the header strip, which is
///                         inert on most screens; pick deliberately, these are real taps in a real
///                         app)
///
/// Nothing here asserts on the host's behaviour. `testDescribeExternalApp` taps nothing at all — run
/// it first to see what is on screen and choose a region that does not activate anything.
final class ExternalAppMeasureUITests: XCTestCase {

    private func env(_ key: String) -> String? {
        guard let raw = ProcessInfo.processInfo.environment[key]?
            .trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        return raw
    }

    private func number(_ key: String, _ fallback: Double) -> Double {
        guard let raw = env(key), let value = Double(raw) else { return fallback }
        return value
    }

    private func target() throws -> XCUIApplication {
        guard let bundleId = env("TG_TARGET_BUNDLE_ID") else {
            throw XCTSkip("set TG_TARGET_BUNDLE_ID to the app under measurement")
        }
        let app = XCUIApplication(bundleIdentifier: bundleId)
        app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 60),
                      "\(bundleId) did not come to the foreground")
        // A cold launch of a real app is not instant, and taps landing during a splash screen are
        // taps the app's own touch observer may not be installed for yet.
        Thread.sleep(forTimeInterval: number("TG_SETTLE", 8.0))
        return app
    }

    /// Read-only: prints the element tree so a tap region can be chosen from evidence.
    func testDescribeExternalApp() throws {
        let app = try target()
        print("\n===== external app tree =====\n\(app.debugDescription)\n===== end external app tree =====\n")
        add(XCTAttachment(string: app.debugDescription))
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.lifetime = .keepAlways
        add(shot)
    }

    /// Diagnostic: can the *device* reach the ingest host at all? A host app whose telemetry never
    /// arrives is indistinguishable from a host app that detected nothing, and the two have entirely
    /// different fixes. Drives Safari rather than the app under test, because it must answer the
    /// network question without depending on the SDK's own transport.
    ///
    ///   TG_PROBE_URL   the URL to load (e.g. http://192.168.1.24:8000/ui)
    ///   TG_PROBE_TEXT  a string that only appears when the page really loaded
    func testDeviceCanReachIngestHost() throws {
        guard let probe = env("TG_PROBE_URL") else {
            throw XCTSkip("set TG_PROBE_URL to the ingest host's URL")
        }
        let expected = env("TG_PROBE_TEXT") ?? "TouchGuard"
        let safari = XCUIApplication(bundleIdentifier: "com.apple.mobilesafari")
        safari.launch()
        XCTAssertTrue(safari.wait(for: .runningForeground, timeout: 30), "Safari did not launch")

        let field = safari.textFields["TabBarItemTitle"].exists
            ? safari.textFields["TabBarItemTitle"]
            : safari.otherElements["TabBarItemTitle"]
        if field.waitForExistence(timeout: 10) {
            field.tap()
        } else {
            safari.textFields.firstMatch.tap()
        }
        Thread.sleep(forTimeInterval: 1.0)
        safari.typeText(probe + "\n")
        Thread.sleep(forTimeInterval: number("TG_PROBE_WAIT", 12.0))

        let tree = safari.debugDescription
        let reached = tree.contains(expected)
        let verdict = reached ? "YES — the device can talk to the backend"
                              : "NO — the device cannot reach this host"
        print("\n===== ingest reachability =====\nurl: \(probe)"
              + "\nlooking for: \(expected)"
              + "\nreached: \(verdict)"
              + "\n===== end ingest reachability =====\n")
        add(XCTAttachment(string: tree))
    }

    /// The field case, against a host app: distinct coordinates, uniform hold, irregular sleeps
    /// standing in for WebDriver round-trip latency. This is what spec §6.3 exists to catch.
    func testTapsAtDistinctCoordinatesOnExternalApp() throws {
        let app = try target()
        let count = Int(number("TG_TAP_COUNT", 14))
        let x0 = number("TG_TAP_X0", 0.10)
        let x1 = number("TG_TAP_X1", 0.90)
        let y = number("TG_TAP_Y", 0.06)
        let latency = [0.31, 0.14, 0.48, 0.20, 0.52, 0.17, 0.36, 0.25, 0.41, 0.19, 0.34, 0.22, 0.45]

        print("injecting \(count) taps across x \(x0)…\(x1) at y \(y)")
        for i in 0..<count {
            let dx = count == 1 ? x0 : x0 + (x1 - x0) * Double(i) / Double(count - 1)
            app.coordinate(withNormalizedOffset: CGVector(dx: dx, dy: y)).tap()
            Thread.sleep(forTimeInterval: latency[i % latency.count])
        }
        // The host reports on its own interval; leave time for one report to leave the device.
        Thread.sleep(forTimeInterval: number("TG_DRAIN", 12.0))
        print("\n===== external app taps =====\ninjected \(count) taps, y=\(y), x \(x0)…\(x1)"
              + "\nread the verdict from the host's telemetry, not from here"
              + "\n===== end external app taps =====\n")
    }
}
