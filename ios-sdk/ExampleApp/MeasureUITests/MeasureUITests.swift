import XCTest

/// The injection harness, and the reason it is XCUITest rather than Appium: Appium's iOS driver *is*
/// XCUITest. WebDriverAgent is an XCUITest bundle, and `driver.find_element(...).click` bottoms out
/// in `XCUIElement.tap()`. So the events these tests inject reach the app through the same path a
/// Ruby Appium suite's do, minus a WebDriver round trip — which means the contact shape and the
/// timestamps the app observes are the same, and only the *intervals* differ.
///
/// These tests do not assert. They measure: each one drives a known tap pattern and prints what the
/// app observed, so the numbers can be compared against a human run on the same screen.
final class MeasureUITests: XCTestCase {

    override func setUpWithError() throws {
        continueAfterFailure = false
    }

    private func launch() -> XCUIApplication {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.buttons["tapTarget"].waitForExistence(timeout: 20),
                      "the measurement screen must be on top")
        app.buttons["resetBot"].tap()
        return app
    }

    private func dump(_ app: XCUIApplication, _ title: String) {
        // The trace view is polled every 150 ms; give the last tap time to land, and the SDK's
        // analysis throttle (120 ms here) time to run once more.
        Thread.sleep(forTimeInterval: 1.5)
        let text = app.staticTexts["trace"].label
        print("\n===== \(title) =====\n\(text)\n===== end \(title) =====\n")
        add(XCTAttachment(string: text))
    }

    /// What `element.click` in Appium does: `XCUIElement.tap()`, no explicit duration.
    func testTwelveDefaultTaps() throws {
        let app = launch()
        let target = app.buttons["tapTarget"]
        for _ in 0..<12 { target.tap() }
        dump(app, "tap() x12")
    }

    /// What Appium's `mobile: touchAndHold` / an explicit-duration tap does.
    func testTwelvePressesWithAFixedDuration() throws {
        let app = launch()
        let target = app.buttons["tapTarget"]
        for _ in 0..<12 { target.press(forDuration: 0.1) }
        dump(app, "press(forDuration: 0.1) x12")
    }

    /// The field case: distinct coordinates, so `repetition` and `coordinate` stay innocent, and
    /// irregular sleeps standing in for WebDriver round-trip latency.
    func testTwelveTapsAtDistinctCoordinatesWithIrregularSleeps() throws {
        let app = launch()
        let target = app.buttons["tapTarget"]
        let latency = [0.31, 0.14, 0.48, 0.20, 0.52, 0.17, 0.36, 0.25, 0.41, 0.19, 0.34]
        for i in 0..<12 {
            // Walk across the button's width so no two taps share a coordinate.
            let dx = 0.12 + 0.06 * Double(i % 12)
            target.coordinate(withNormalizedOffset: CGVector(dx: min(dx, 0.9), dy: 0.5)).tap()
            if i < latency.count { Thread.sleep(forTimeInterval: latency[i]) }
        }
        dump(app, "distinct coordinates + irregular sleeps x12")
    }
}
