# TouchGuard on iOS — integration guide

iOS 14+, Swift 6 language mode, Swift Package Manager. No third-party dependency, and **no private
API** — the touch observer is a documented `UIGestureRecognizer`, not a `sendEvent` swizzle.

```swift
// Package.swift
dependencies: [
    .package(url: "https://github.com/erdncyz/touchguard-sdk-design.git", from: "1.0.0")
],
targets: [
    .target(name: "MyApp", dependencies: [
        .product(name: "TouchGuard", package: "touchguard-sdk-design")
    ])
]
```

In Xcode: **File ▸ Add Package Dependencies…**, paste the URL, add the `TouchGuard` product. Two
products exist: `TouchGuard` is what an app links; `TouchGuardCore` is the pure engine with no UIKit
dependency, useful on its own for replaying recorded gestures or calibrating offline.

## Three lines of integration

```swift
import TouchGuard

@main
struct MyApp: App {
    init() {
        TouchGuard.shared.initialize()   // idempotent; call from the main thread at launch
        TouchGuard.shared.start()
    }
    var body: some Scene { WindowGroup { RootView() } }
}
```

UIKit lifecycle instead:

```swift
func application(_ app: UIApplication, didFinishLaunchingWithOptions _: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
    TouchGuard.shared.initialize()
    TouchGuard.shared.start()
    return true
}
```

That is everything. **No `UIApplication` subclass, no `@main` change, no view modifier, no gesture to
forward, no `Info.plist` entry, no usage-description string** — the SDK requests no permission and
touches no permission-gated API.

Then, wherever a decision is made:

```swift
switch TouchGuard.shared.getClassification() {
case .human:      proceed()
case .automation: raiseRiskScore()   // never the sole authority
case .unknown:    proceed()          // unknown is not guilt
}
```

**Treat `.unknown` as "no evidence", never as suspicion.** A short session, a device that reports no
pressure, or a VoiceOver user will legitimately produce it. Blocking on `.unknown` turns this SDK
into a false-positive generator, which is precisely what the design exists to avoid.

## How touches are observed, and why it is safe

A `UIGestureRecognizer` subclass is attached to each of the app's windows. It is passive in a
specific, testable sense: **it never assigns `state`**, so it never recognizes and never fails,
therefore it never sends an action, never cancels touches in a view, and never enters the exclusion
relationships that make recognizers interfere with one another. `cancelsTouchesInView` is false and
both `delaysTouches*` flags are off. Your own gestures behave exactly as they did before.

The alternatives were rejected deliberately. Swizzling `UIWindow.sendEvent(_:)` is what many SDKs
do; it is a runtime modification of a UIKit class that every other SDK in the process may also be
modifying, with no defined ordering, and a crash in event delivery would be attributable to us.
Subclassing `UIApplication` would force the host to change its `@main`. Windows are held weakly, so
a dismissed window still deallocates.

## The API

| Call | What it does |
|---|---|
| `initialize(_ config: TouchGuardConfig = .init())` | idempotent; one keychain read. Main thread, at launch |
| `start()` / `stop()` | begin/end observation. `stop()` clears the in-memory history |
| `setUserId("usr_f298ab029")` | attaches your opaque id; rotates the session if the user changed, and reports the change at once |
| `clearUser()` | logout: `userId = nil`, new session, history dropped — reporting continues anonymously |
| `resetSession()` | new `sessionId`, history cleared, `installationId` preserved |
| `setContext(.payment)` | labels what the user is doing. Reported; never changes the verdict |
| `getClassification()` | `.human` / `.automation` / `.unknown` |
| `getResult()` | the verdict plus score, confidence, gesture count and identities |
| `evaluateAction("PAYMENT_CONFIRM")` | evaluates **synchronously**, so the answer describes the tap being decided rather than one from 250 ms ago. Measured at 0.19 ms release / 4.45 ms debug |
| `classificationUpdates` | `AsyncStream<TouchClassification>`, starting with the current value |
| `installationId()` / `sessionId()` | for correlating with your own logs |
| `debugSnapshot()` | every signal, sub-feature and weight — only when `debugLogging` is true |
| `setTransport(_:)` | your network layer, if you want reports sent |

```swift
Task {
    for await verdict in TouchGuard.shared.classificationUpdates {
        await MainActor.run { badge.isHidden = (verdict != .automation) }
    }
}
```

Analysis runs on a serial `.utility` queue: it must not compete with the frames the host is
rendering, and serial ordering means two overlapping gesture completions cannot deliver a stale
verdict after a fresh one.

### `userId` is yours, and it must be opaque

Pass something meaningless outside your own systems — `"usr_f298ab029"`, not an email address, phone
number or name. It is kept in memory only, never persisted, and never derived: the SDK has no way to
read an account identifier and does not try.

Take it from your login state, and hook the place that state is *written* rather than the screens
that read it — usually one property setter or one store — so login and logout stay in step with a
single call site:

```swift
if let account = session.currentAccount {
    TouchGuard.shared.setUserId("acct_\(account.numericId)")   // opaque key, nothing else
} else {
    TouchGuard.shared.clearUser()          // not logged in is a real state, not a gap to fill
}
```

Two traps live here. A logged-in user model is usually the one type in the app that carries the
e-mail, the display name *and* the access token, all a few characters from the field you want — pick
the opaque numeric key deliberately. And `clearUser()` on logout is not cosmetic: it starts a new
session, so the next person on a shared handset does not inherit the previous one's gesture history
(§82). Anonymous reporting is fully supported and does not stop: `clearUser()` rotates the session,
it does not call `stop()`, so the SDK keeps analysing and keeps reporting with `userId` absent. The
backend creates no user row for that traffic, which is why it appears under Installations in the
console (`GET /v1/installations?identity=anonymous`) and never under a user — an empty user list after
logout means "nobody is signed in", not "reporting stopped".

A change of identity is reported the moment you make it, and is the one report the transport's rate
limiter is not allowed to drop. The backend attributes an installation to whoever the newest report
named, and nothing else the SDK sends carries that fact: a person who signs in and then reads a screen
without touching it produces no further analysis, so a login left waiting for the next gesture would
leave the device sitting in the console as logged out. For the same reason a report is discarded
rather than sent if the user changed while it was in flight — it describes a state that is no longer
true.

### What is persisted

One random UUID, the `installationId`, in the keychain under service `com.touchguard.identity`:

- `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` — readable in the background after the first
  unlock, and never migrated to a new device by a backup restore.
- `kSecAttrSynchronizable: false` — explicitly out of iCloud Keychain, so an installation id cannot
  become a cross-device identifier by accident.
- No keychain sharing group, so no other app can read it.

It is not derived from any hardware value: not `identifierForVendor`, not the advertising identifier,
not the serial, not the MAC address. Deleting the app loses it and a reinstall is a new installation.
That is intended, not a limitation to work around.

## Configuration

Thresholds are configuration, never constants in code. Defaults are the calibrated values from
[`shared/detection-spec.md`](../shared/detection-spec.md); change them only with the false-positive
suite in front of you.

```swift
var config = TouchGuardConfig()
config.detection.minimumGestures = 3         // never decide on one touch
config.detection.automationThreshold = 0.75
config.detection.minimumConfidence = 0.50
config.detection.maxGestureHistory = 100     // the RAM bound and the privacy bound
config.privacyMode = .strict                 // production default
config.sessionTimeoutMinutes = 30
config.enableRemoteReporting = false         // opt-in; no default endpoint
config.analysisMinIntervalMillis = 250
TouchGuard.shared.initialize(config)
```

Out-of-range values are clamped to the default rather than trapping, and each substitution is
recorded in `debugSnapshot()?.configViolations`. Calling `initialize` again with a new config applies
it without losing the installation id or the current session.

No threshold change can make `.automation` reachable from a single signal: two independent signals
must each exceed 0.70 first, and that gate is not configurable away.

## Privacy modes

`.strict` (default) transmits the verdict, score, confidence, gesture count and the device
whitelist. `.balanced` adds the five signal values and gesture-type counts — irreversible aggregates
("trajectory = 0.31" reconstructs nothing), but behavioral, so opt-in.

Neither mode transmits or writes to disk a coordinate, a pressure reading, a timestamp series or a
gesture path. `TelemetryPayload` has no field capable of expressing them.

## Sending reports

No bundled networking, no endpoint compiled in. An SDK shipping its own authenticated transport must
ship a credential, and a credential in an app bundle is a credential an attacker has (§95). Inject
the networking you already have:

```swift
struct MyTransport: TelemetryTransport {
    func send(_ payload: TelemetryPayload) async -> Bool {
        await MyAPI.post(payload)   // your auth, your retry policy
    }
}
TouchGuard.shared.setTransport(MyTransport())
```

Implementations must not block and must not throw; any failure is treated as "not reported". See
[`docs/backend.md`](backend.md) for the reference receiver.

### Or link the reference transport

Writing that transport by hand means writing the HMAC signing string, the body-by-hash binding, a
send throttle, key caching, and 401-driven key refresh — about 150 lines, and the parts that are easy
to get subtly wrong are the parts that fail silently. `TouchGuardTransport` is an **opt-in third
product** of the same package that does all of it:

```swift
import TouchGuard
import TouchGuardTransport

var configuration = HTTPTelemetryTransport.Configuration(
    baseURL: URL(string: "https://tg.example.com")!   // your deployment; the SDK names no default
)
configuration.minimumReportInterval = 5               // 20:1 against the 250 ms analysis interval

// The only thing you supply: a call to *your own* backend, over the session it has already
// authenticated. Nothing in the SDK can mint a key — only your server knows the caller is genuine.
let keys = KeychainIngestKeyProvider { installationId in
    try await MyAPI.provisionTouchGuardKey(installationId: installationId)
}

TouchGuard.shared.setTransport(HTTPTelemetryTransport(configuration, keyProvider: keys))
```

On your side, that one call forwards to the provisioning endpoint with the server-to-server
credential — see "Provisioning a key at runtime" in [`docs/backend.md`](backend.md#provisioning-a-key-at-runtime).
The provisioning key stays on your server; the app only ever sees the ingest key minted for its own
installation.

#### …or with nothing but the base URL

If there is no backend of yours to ask, and the deployment has `TG_SELF_ENROLLMENT_ENABLED=true`, the
fetch closure can call the collector directly. The app then holds no credential at all and the whole
client-side configuration is one URL:

```swift
let keys = KeychainIngestKeyProvider { installationId in
    var request = URLRequest(url: baseURL
        .appendingPathComponent("v1/installations/\(installationId)/enroll"))
    request.httpMethod = "POST"
    let (data, response) = try await URLSession.shared.data(for: request)
    // 201 → {"secret": "…"}. 409 means this installation already enrolled (it was revoked or
    // rotated) and 503 means the deployment has self-enrollment off; neither is worth retrying, so
    // latch it and stop asking rather than spending a request per report interval.
    guard (response as? HTTPURLResponse)?.statusCode == 201,
          let secret = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["secret"]
              as? String
    else { throw EnrollmentError.refused }
    return secret
}
```

Use `URLSession` directly rather than your app's API client: a client wired to the UI can raise a
maintenance modal or a session-expired login sheet, and a background telemetry key fetch must never
cause a dialog the user did not ask for.

Read "Self-enrollment, when the base URL has to be enough" in
[`docs/backend.md`](backend.md#self-enrollment-when-the-base-url-has-to-be-enough) before choosing
this. The short version: the key stays out of the bundle, but an open endpoint cannot tell your app
from anyone else who can reach it, so a signature no longer proves the sender is a real copy of the
app. Enrollment is once per installation, so a revoked install stops reporting for good instead of
re-admitting itself.

What the module handles so an integration does not have to:

| Concern | Behaviour |
|---|---|
| Signing | `HMAC-SHA256(key, "ts.nonce.sha256(body))")`, signed over the exact bytes POSTed |
| Throttling | one report per `minimumReportInterval`, spent on the *attempt* so an outage cannot be retried at 4 Hz. A login or logout is exempt: it still spends the slot, but it is never dropped |
| Key storage | keychain, `AfterFirstUnlockThisDeviceOnly`, non-synchronizable, per installation |
| Key refresh | a `401` discards the cached key, re-fetches, and retries **once** with a fresh nonce |
| Cold-start races | single-flight, so two concurrent reports cause one provisioning call |
| `429` | honours `Retry-After` before attempting again |
| Plaintext HTTP | refused unless `allowsInsecureHTTP = true`, and never downgraded silently |
| Failures | logged, never thrown, never queued to disk — a stale verdict is worth less than the next one |

Still no endpoint, no credential and no HTTP client inside `TouchGuard` itself: an integration that
does not link `TouchGuardTransport` contains none of this, which is why it is a separate product
rather than a flag.

Set `configuration.debugLogging = true` while wiring it up. A rejected report logs the status and the
server's message — the difference between five minutes and an afternoon, because a silent `400` on a
field name looks exactly like "the SDK isn't working".

## Accessibility

VoiceOver, Switch Control and AssistiveTouch produce synthetic-looking events on behalf of a real
person. When one is active, TouchGuard requires 3× more gestures and dampens confidence, so those
sessions resolve to `.unknown` rather than to an accusation. `TouchGuardResult.accessibilityActive`
reports it. **Do not treat that flag as risk.**

## Debugging an unexpected verdict

```swift
var config = TouchGuardConfig()
config.debugLogging = true
TouchGuard.shared.initialize(config)

guard let s = TouchGuard.shared.debugSnapshot() else { return }
print("raw \(s.rawScore) → gated \(s.result.automationScore)")
for (name, signal) in s.signals { print("\(name) = \(signal.value as Any) (\(signal.availability))") }
```

`rawScore` is the fused score *before* the corroboration gate; `result.automationScore` is after. A
large gap means one signal fired alone and the gate correctly refused to escalate it.
`debugSnapshot()` returns `nil` unless `debugLogging` is on.

`ios-sdk/ExampleApp` is a SwiftUI dashboard showing all of it live — verdict, score, confidence,
each signal with its availability, gesture-type counts — and is the fastest way to see how your own
gestures score.

To point an automation harness at that dashboard and read the raw `UITouch` values it produced —
hold times, intra-tap sample counts, contact radius, force capability — run
`tools/measure_ios_touches.sh`. It drives the app on a connected device with injected taps through
XCUITest, which is the same mechanism Appium's iOS driver uses, and prints the comparison against a
hand-tapped baseline. See [`docs/measurement-harness.md`](measurement-harness.md).

## Testing on a real device, against the local backend

The engine is fully verified on a laptop (below), but the *collector* is not: a real handset is the
only place where actual finger pressure, contact area, refresh rate and touch cadence exist. This is
the loop for that.

**1. Add the package.** In Xcode, *File → Add Package Dependencies… → Add Local…* and pick
`ios-sdk/`, then add both `TouchGuard` and `TouchGuardCore` to the app target. In `project.pbxproj`
that is an `XCLocalSwiftPackageReference` with a `relativePath`, two
`XCSwiftPackageProductDependency` entries pointing at it, and two `PBXBuildFile`s in the Frameworks
phase. `xcodebuild -list` prints `TouchGuard: … @ local` once it resolved.

**2. Publish the backend on the LAN.** `docker-compose.yml` binds the API to `127.0.0.1`, so a phone
cannot reach it. The overlay changes only that:

```bash
docker compose -f docker-compose.yml -f docker-compose.device.yml up -d --build api
ipconfig getifaddr en0        # the address to put in the app
```

Bring it down (`docker compose down`) when the test is over — while it is up, everything on that
network can reach an API that speaks plain HTTP and serves `/ui`.

**3. Give the host app a signed transport.** The SDK has none, by design (§95). The short path is to
add the `TouchGuardTransport` product as well and point it at the LAN address with
`allowsInsecureHTTP = true`, handing it a fetch closure that returns `TG_DEV_SHARED_INGEST_KEY` — the
shared development key the backend accepts from any installation and refuses outright when
`TG_ENVIRONMENT=production`:

```swift
#if DEBUG
var configuration = HTTPTelemetryTransport.Configuration(baseURL: URL(string: "http://<mac-ip>:8000")!)
configuration.allowsInsecureHTTP = true      // LAN test rig only
configuration.debugLogging = true
let keys = KeychainIngestKeyProvider.inMemory { _ in "dev-shared-ingest-key" }
TouchGuard.shared.setTransport(HTTPTelemetryTransport(configuration, keyProvider: keys))
#endif
```

The shared key is the shortest path and the one thing here that cannot follow you to production. If
you would rather wire the rig the same way the shipped app will be wired, drop the `#if DEBUG` and use
the self-enrollment closure from ["…or with nothing but the base URL"](#or-with-nothing-but-the-base-url)
instead — compose already sets `TG_SELF_ENROLLMENT_ENABLED=true`, so it works against this rig
unchanged, and there is then no development-only branch to remember to delete.

Rolling your own instead is a debug-only ~60 lines in the host app: serialize the payload to the shape
in `shared/schemas/telemetry.schema.json`, then

```swift
let signing = "\(timestampMillis).\(nonce).\(sha256Hex(body))"
let signature = hmacSHA256Hex(key: ingestKey, message: signing)   // CryptoKit
// headers: X-TG-Installation, X-TG-Timestamp, X-TG-Nonce, X-TG-Signature
```

The body is bound in **by hash**, so the bytes signed are the bytes sent — sign the `Data` you are
about to POST, never a re-serialization of the same object.

Three things bite here:

- **Rate limits.** The SDK re-analyses every `analysisMinIntervalMillis` (250 ms by default) and
  reports each time. The backend allows 60 requests per minute per installation. Throttle in the
  transport — a report every 5 s is plenty, and a console row every 250 ms is unreadable anyway.
- **ATS.** A plain-HTTP LAN address needs `NSAllowsArbitraryLoads` (or a
  `NSExceptionDomains` entry for that address) in the host app's `Info.plist`. Debug builds only.
- **Keep it behind `#if DEBUG`.** Including the ingest key: a release build should contain no
  TouchGuard endpoint and no credential. In production the transport gets a per-installation key
  from the host app's own authenticated backend at runtime.

**4. Watch it.** `open http://<mac-ip>:8000/ui` — there is no key to enter — and the installation
appears as a device row with its gesture count, human/automation/undecided tallies, and one row per
session — one per visit to the app, because the integration rotates the session when the app returns
to the foreground. Expect `UNKNOWN` for the
first three gestures and a verdict from about the fourth — that is the confidence floor doing its
job, not a failure (§27).

**Or check the whole rig in one command.** `tools/verify_ios_integration.py` runs on the Mac and tests
the parts that break outside the backend — the API bound to loopback so no device can reach it, a base
URL left behind by DHCP, ATS, a stale key:

```bash
python3 tools/verify_ios_integration.py            # preflight: config → reachability → signed round trip
python3 tools/verify_ios_integration.py --watch     # then touch the app; each new report prints as it lands
```

It finds the app's `TouchGuardManager.swift` itself (or pass `--app-config`) and reads the base URL,
key, interval and privacy mode out of it, so the check runs against what the app is actually
configured to do rather than against a value repeated by hand. Every failure prints a `fix:` line. An
app that self-enrolls is checked through the endpoint it actually calls: the round trip signs with a
freshly enrolled key rather than the shared one, and a deployment with enrollment switched off is
named as the reason nothing will land.

It also runs **negative controls** — a tampered body, a replayed nonce, an old timestamp, an
undeclared field, an unsigned request must each be refused, and a rotated key must invalidate its
predecessor. Without them a green run would only prove the backend accepts things, which is not the
same as verifying signatures. It erases the probe rows it writes (`--skip-cleanup` to keep them).

## Building and testing this repository

```bash
cd ios-sdk
swift test                                   # 129 tests: engine, platform shell, shared parity, transport
swift test --filter TouchGuardTransportTests # signing vector, key lifecycle, envelope vs the schema
swift test --filter VectorParityTests        # the ±0.001 cross-platform contract
swift test --filter PerformanceTests         # the budget in docs/performance.md
swift test -c release --filter PerformanceTests   # the configuration an app actually links
xcodebuild -scheme TouchGuard -destination 'generic/platform=iOS Simulator' build
```

`swift test` runs on macOS, with no simulator, because `TouchGuardCore` imports nothing but the
standard library and the UIKit files in `TouchGuard` sit behind `#if canImport(UIKit)`. On macOS the
platform shell degrades to its injectable seams and the facade still builds and tests — which is why
the whole engine is verifiable on a laptop, and why the same `shared/test-vectors` can hold this port
and the Kotlin one to identical numbers.

Everything builds in Swift 6 language mode with full concurrency checking. There is one
`@unchecked Sendable`, on the touch observer, with its invariant stated at the declaration: every
stored property is touched only inside a `@MainActor` method.

## Do not do this

- **Do not block a user on `.automation` alone.** The client runs on hardware an attacker controls
  and can be patched. Combine it with server-side evidence —
  [`docs/threat-model.md`](threat-model.md), T12 and T13.
- **Do not describe this as 100 % bot detection.** It is not; the threat model says which threats
  cannot be honestly claimed.
- **Do not treat `.unknown` or `accessibilityActive` as risk.**
- **Do not pass an email, phone number or name as `userId`.**
- **Do not put the provisioning key in the app.** It mints an ingest key for *any* installation id, so
  in a bundle it is a key to the whole fleet. The app calls your backend; your backend holds that key.
  Self-enrollment is the supported way for an app to get a key without one — an endpoint that mints
  only for the id in its own path, once, is a different thing from a credential that mints for any id.
- **Do not ship the shared development ingest key.** It is accepted from any installation, which is the
  opposite of a per-installation credential. The backend refuses it under `TG_ENVIRONMENT=production`,
  but a release build should not contain it in the first place.
- **Do not call `getResult()` in a loop expecting fresh analysis.** It returns the last computed
  verdict; analysis is throttled to 4 Hz by design. Use `evaluateAction()` for an answer about the
  touch happening right now.
