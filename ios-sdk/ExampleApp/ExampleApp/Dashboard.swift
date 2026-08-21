import SwiftUI
import TouchGuard
import TouchGuardCore

/// A live debug dashboard.
///
/// Two things to try. Scroll and tap by hand and watch it settle on HUMAN with a rising confidence.
/// Then drive it with an automation harness — an XCUITest loop tapping the same point at a fixed
/// interval is the easiest one to reach for — and watch the timing and coordinate signals saturate
/// and the verdict flip.
///
/// Note there is no TouchGuard call anywhere in this view's touch handling. The numbers come from
/// observation the SDK set up on its own.
struct Dashboard: View {

    @State private var classification: TouchClassification = .unknown
    @State private var snapshot: DebugSnapshot?
    @State private var lastAction: String?
    @State private var userId: String?

    var body: some View {
        NavigationView {
            List {
                Section { VerdictCard(classification: classification, snapshot: snapshot) }
                Section("Signals") { SignalsCard(snapshot: snapshot) }
                Section("Identity") { IdentityCard(userId: userId, snapshot: snapshot) }
                Section("Controls") {
                    Controls(onUser: apply(userId:), onEvaluate: evaluate)
                    if let lastAction {
                        Text("evaluateAction → \(lastAction)").font(.system(.caption, design: .monospaced))
                    }
                }
                Section {
                    ForEach(0..<40, id: \.self) { index in PlaygroundRow(index: index) }
                } header: {
                    Text("Playground")
                } footer: {
                    Text("Scroll, fling, long-press and drag. Every touch here is observed; none of "
                         + "it is stored, sent, or written to disk.")
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("TouchGuard")
        }
        // The verdict is pushed; the snapshot is polled, because it is a debug view of internal state
        // and the SDK deliberately does not emit a stream of it.
        .task {
            for await value in TouchGuard.shared.classificationUpdates {
                classification = value
            }
        }
        .task {
            while !Task.isCancelled {
                snapshot = TouchGuard.shared.debugSnapshot()
                try? await Task.sleep(nanoseconds: 150_000_000)
            }
        }
    }

    private func apply(userId id: String?) {
        if let id {
            TouchGuard.shared.setUserId(id)
        } else {
            TouchGuard.shared.clearUser()
        }
        userId = id
    }

    private func evaluate() {
        TouchGuard.shared.setContext(.payment)
        let result = TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")
        lastAction = "\(result.classification.rawValue) score=\(fmt(result.automationScore)) "
            + "conf=\(fmt(result.confidence))"
    }
}

private struct VerdictCard: View {
    let classification: TouchClassification
    let snapshot: DebugSnapshot?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(classification.rawValue)
                .font(.system(size: 32, weight: .bold))
                .foregroundColor(color)

            if let s = snapshot {
                Text(s.reason.describe).font(.subheadline)
                VStack(alignment: .leading, spacing: 2) {
                    Mono("automationScore  \(fmt(s.result.automationScore))   (raw \(fmt(s.rawScore)))")
                    Mono("confidence       \(fmt(s.result.confidence))")
                    Mono("gestures         \(s.result.gestureCount) in window, "
                         + "\(s.result.totalGesturesObserved) total")
                    Mono("samples          \(s.samplesObserved)")
                    Mono("strong signals   \(s.strongSignalCount) (2 required to accuse)")
                    Mono("analysis         \(s.analysisDurationMillis) ms")
                    if s.decisiveReplay { Mono("replay override  ACTIVE") }
                    if s.result.accessibilityActive {
                        Mono("accessibility    active → damped toward UNKNOWN")
                    }
                    if !s.configViolations.isEmpty {
                        Mono("config           \(s.configViolations.count) value(s) fell back to default")
                    }
                }
            } else {
                Text("waiting for gestures…").font(.subheadline).foregroundColor(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var color: Color {
        switch classification {
        case .human: return Color(red: 0.30, green: 0.69, blue: 0.31)
        case .automation: return Color(red: 0.90, green: 0.22, blue: 0.21)
        case .unknown: return Color(red: 1.00, green: 0.70, blue: 0.00)
        }
    }
}

private struct SignalsCard: View {
    let snapshot: DebugSnapshot?

    var body: some View {
        if let signals = snapshot?.signals {
            VStack(alignment: .leading, spacing: 2) {
                ForEach(signals, id: \.0) { name, reading in
                    Mono(name.padding(toLength: 12, withPad: " ", startingAt: 0)
                         + "w=" + fmt(reading.weight) + "  " + shown(reading))
                }
            }
            Text("An unavailable signal is dropped and its weight renormalized away — a missing "
                 + "feature never raises risk.")
                .font(.caption)
                .foregroundColor(.secondary)
        } else {
            Mono("—")
        }
    }

    private func shown(_ reading: SignalReading) -> String {
        guard reading.availability.isPresent, let value = reading.value else {
            return String(describing: reading.availability)
        }
        return fmt(value) + "  " + bar(value)
    }
}

private struct IdentityCard: View {
    let userId: String?
    let snapshot: DebugSnapshot?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Mono("userId          \(userId ?? "(anonymous)")")
            Mono("installationId  \(TouchGuard.shared.installationId() ?? "—")")
            Mono("sessionId       \(TouchGuard.shared.sessionId() ?? "—")")
            if let d = snapshot?.result.device {
                Mono("device          \(d.manufacturer ?? "?") \(d.model ?? "?"), iOS \(d.osVersion ?? "?")")
                Mono("screen          \(d.screenWidth ?? 0)×\(d.screenHeight ?? 0) @ \(fmt(d.screenDensity ?? 0))")
                Mono("simulator       \(d.isEmulator.map(String.init) ?? "?")  (context only, never risk)")
            }
            if let persisted = snapshot?.identityPersisted, !persisted {
                Mono("keychain        unavailable → identity is memory-only")
            }
        }
        Text("installationId is a random UUID in the keychain. No identifierForVendor, no advertising "
             + "id, no serial number, no IMEI — it identifies an install, not a device or a person.")
            .font(.caption)
            .foregroundColor(.secondary)
    }
}

private struct Controls: View {
    let onUser: (String?) -> Void
    let onEvaluate: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Button("Log in") { onUser("usr_f298ab029") }.buttonStyle(.borderedProminent)
                Button("Switch user") { onUser("usr_other_7712") }.buttonStyle(.bordered)
                Button("Log out") { onUser(nil) }.buttonStyle(.bordered)
            }
            HStack(spacing: 10) {
                Button("Reset session") { TouchGuard.shared.resetSession() }.buttonStyle(.bordered)
                Button("Confirm payment", action: onEvaluate).buttonStyle(.borderedProminent)
            }
            Text("Logging in, switching user and resetting all rotate the session and clear the "
                 + "gesture history; the installation id stays put.")
                .font(.caption)
                .foregroundColor(.secondary)
        }
    }
}

private struct PlaygroundRow: View {
    let index: Int

    var body: some View {
        HStack(spacing: 12) {
            RoundedRectangle(cornerRadius: 8)
                .fill(Color.accentColor)
                .frame(width: 36, height: 36)
            VStack(alignment: .leading) {
                Text("Item \(index + 1)").fontWeight(.medium)
                Text("scroll, fling, long-press, drag")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
        }
    }
}

private struct Mono: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(.system(size: 12, design: .monospaced))
    }
}

private func fmt(_ v: Double) -> String {
    String(format: "%.3f", v)
}

/// A crude bar, because a number moving from 0.31 to 0.94 is easier to feel than to read.
private func bar(_ v: Double) -> String {
    let filled = Int(min(max(v, 0.0), 1.0) * 10)
    return String(repeating: "█", count: filled) + String(repeating: "·", count: 10 - filled)
}
