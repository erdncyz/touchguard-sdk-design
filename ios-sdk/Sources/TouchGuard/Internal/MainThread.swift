import Foundation

/// Calling a `@MainActor` API synchronously from wherever the host called us.
///
/// The SDK's public API is synchronous and non-throwing by design — `getClassification()` is meant
/// to be callable on the line before a payment confirmation — but several of the values it needs
/// (`UIScreen.bounds`, `UIDevice.systemVersion`, `UIAccessibility` flags) are main-actor isolated.
/// Making the public API `async` to satisfy the compiler would push the concurrency problem into
/// every host app for no benefit, so it is solved once, here.
///
/// The reentrancy check matters: the host may call `getResult()` from a button handler, which is
/// already the main thread, and `DispatchQueue.main.sync` from the main thread deadlocks.
enum MainThread {

    /// Runs `body` on the main actor and returns its value, blocking the caller until it completes.
    ///
    /// Safe from the main thread (runs inline) and from any other thread (`main.sync`). It is never
    /// called while holding a lock that the main thread could contend for — the facade's locked
    /// regions never touch UIKit — so it cannot deadlock in that direction either.
    static func sync<T: Sendable>(_ body: @MainActor () -> T) -> T {
        if Thread.isMainThread {
            return MainActor.assumeIsolated { body() }
        }
        return DispatchQueue.main.sync { MainActor.assumeIsolated { body() } }
    }

    /// Fire-and-forget on the main actor, inline if already there.
    static func async(_ body: @escaping @MainActor @Sendable () -> Void) {
        if Thread.isMainThread {
            MainActor.assumeIsolated { body() }
        } else {
            DispatchQueue.main.async { MainActor.assumeIsolated { body() } }
        }
    }
}

extension MainActor {
    /// Spelled as an extension so call sites read `MainActor.runSync { … }` at the point where the
    /// isolation hop is happening.
    static func runSync<T: Sendable>(_ body: @MainActor () -> T) -> T {
        MainThread.sync(body)
    }
}
