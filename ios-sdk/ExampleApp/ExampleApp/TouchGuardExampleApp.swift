import SwiftUI
import TouchGuard

/// The whole integration, in two calls.
///
/// `initialize` and `start()` once at launch — after that no view, view controller or gesture handler
/// needs to know TouchGuard exists. The touch observer attaches itself to the app's windows as they
/// appear, through public UIKit API only (§30): a passive `UIGestureRecognizer` that never changes its
/// own state and never consumes an event, so it cannot interfere with this app's own gestures.
@main
struct TouchGuardExampleApp: App {

    init() {
        TouchGuard.shared.initialize(TouchGuardConfig(
            privacyMode: .strict,
            // Faster than the 250 ms default so the demo feels live while you drag.
            analysisMinIntervalMillis: 120,
            // The dashboard reads debugSnapshot(), which is gated on this flag. Leave it off in a
            // real release build: the snapshot contains behavioral detail.
            debugLogging: true
        ))
        TouchGuard.shared.start()
    }

    var body: some Scene {
        WindowGroup {
            Dashboard()
                .preferredColorScheme(.dark)
        }
    }
}
