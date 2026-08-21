# TouchGuard on Android — integration guide

`minSdk 24`, `compileSdk 36`, JVM target 17, Kotlin 2.4. Two artifacts, both Apache-2.0:

```kotlin
dependencies {
    implementation("com.touchguard:touchguard:1.0.0")
}
```

That is the only line you need. `com.touchguard:touchguard-core` comes in transitively — it is
published separately because it is useful alone (offline calibration, replaying recorded gestures on
a JVM), not because you have to name it.

## Three lines of integration

```kotlin
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        TouchGuard.initialize(this)   // idempotent; safe to call again
        TouchGuard.start()
    }
}
```

That is everything. There is **no view subclassing, no per-screen wiring, no touch delegate to
forward, and no permission**. `initialize` registers `Application.ActivityLifecycleCallbacks` and
wraps each Activity's window callback so it can *observe* `dispatchTouchEvent`; the event is passed
through untouched and never consumed. If your app already wraps the window callback, TouchGuard
chains to yours rather than replacing it.

Then, wherever a decision is made:

```kotlin
when (TouchGuard.getClassification()) {
    TouchClassification.HUMAN      -> proceed()
    TouchClassification.AUTOMATION -> raiseRiskScore()   // never the sole authority
    TouchClassification.UNKNOWN    -> proceed()          // UNKNOWN is not guilt
}
```

**Treat `UNKNOWN` as "no evidence", never as suspicion.** It is what a short session, a device that
reports no pressure, or an accessibility user legitimately produces. Blocking on `UNKNOWN` converts
this SDK from a risk signal into a false-positive generator, which is the one outcome the whole
design is arranged to avoid.

## The API

| Call | What it does |
|---|---|
| `initialize(context, config = TouchGuardConfig())` | idempotent; reads or creates the installation id, installs the collector |
| `start()` / `stop()` | begin/end observation. `stop()` clears the in-memory history |
| `setUserId("usr_f298ab029")` | attaches your opaque id. Starts a new session if the user changed |
| `clearUser()` | logout: `userId = null`, new session, history dropped |
| `resetSession()` | new `sessionId`, history cleared, `installationId` preserved |
| `setContext(TouchContext.PAYMENT)` | labels what the user is doing. Reported; never changes the verdict |
| `getClassification()` | `HUMAN` / `AUTOMATION` / `UNKNOWN` |
| `getResult()` | the verdict plus score, confidence, gesture count and identities |
| `evaluateAction("PAYMENT_CONFIRM")` | evaluates **synchronously** so the answer describes the tap being decided, not one from 250 ms ago. Measured at 0.35 ms |
| `observeClassification()` | `StateFlow<TouchClassification>`, conflated, starts with the current value |
| `installationId()` / `sessionId()` | for correlating with your own logs |
| `debugSnapshot()` | every signal, sub-feature and weight — only when `debugLogging = true` |
| `setTransport(transport)` | your network layer, if you want reports sent |

### `userId` is yours, and it must be opaque

Pass an id that means nothing outside your own systems: `"usr_f298ab029"`, not an email address,
phone number or name. TouchGuard stores it in RAM only, never persists it, and never derives or
guesses it — the SDK has no way to read an account identifier and does not try.

### What is persisted

One random UUID, the `installationId`, in app-scoped `EncryptedSharedPreferences`. Nothing else —
no `userId`, no session, no touch data, no scores. It is not derived from any hardware value: not
`ANDROID_ID`, not IMEI, not the MAC address, not the advertising id, not the serial. Uninstalling
the app loses it and a reinstall is a new installation. That is the intended behavior, not a
limitation to work around.

## Configuration

Thresholds are configuration, never constants in code. The defaults are the calibrated ones from
[`shared/detection-spec.md`](../shared/detection-spec.md); change them only with the false-positive
suite in front of you.

```kotlin
TouchGuard.initialize(
    this,
    TouchGuardConfig(
        detection = DetectionConfig(
            minimumGestures = 10,        // never decide on one touch
            humanThreshold = 0.30,
            automationThreshold = 0.75,
            minimumConfidence = 0.60,
            maxGestureHistory = 100,     // the RAM bound and the privacy bound
        ),
        privacyMode = PrivacyMode.STRICT,        // production default
        sessionTimeoutMinutes = 30,
        enableRemoteReporting = false,           // opt-in, no default endpoint
        analysisMinIntervalMillis = 250,
        debugLogging = false,
    ),
)
```

An out-of-range value is clamped to the default rather than throwing, and the substitution is
recorded in `debugSnapshot().configViolations`. An SDK that crashes the host app over a
misconfiguration has failed at its actual job (§85).

Raising `automationThreshold` makes `AUTOMATION` rarer; lowering it does **not** simply make
detection better, it buys recall with false positives. Also note that no threshold change can make
`AUTOMATION` reachable from a single signal: at least two independent signals must each exceed 0.70
first, and that gate is not configurable away.

## Privacy modes

`STRICT` (default) transmits the verdict, score, confidence, gesture count and the device whitelist.
`BALANCED` adds the five signal values and gesture-type counts — irreversible aggregates
("trajectory = 0.31" reconstructs nothing), but behavioral, therefore opt-in.

Neither mode transmits or writes to disk a coordinate, a pressure reading, a timestamp series or a
gesture path. `TelemetryPayload` has no field capable of expressing them, and the JSON Schema sets
`additionalProperties: false`, so a future edit cannot add one quietly.

## Sending reports

There is no bundled HTTP client and no endpoint compiled into the SDK. That is a security position:
an SDK shipping its own authenticated transport must ship a credential, and a credential in an APK
is a credential an attacker has (§95). Your app already has authenticated networking — inject it:

```kotlin
TouchGuard.setTransport(object : TelemetryTransport {
    override suspend fun send(payload: TelemetryPayload): Boolean =
        myApiClient.postTouchGuard(payload)   // your auth, your retry policy
})
```

Implementations must not block and must not throw; the SDK treats any failure as "not reported" and
carries on. See [`docs/backend.md`](backend.md) for the reference receiver, including the HMAC
scheme and replay window.

## R8 / ProGuard

Nothing to add. `consumer-rules.pro` ships with the AAR: it keeps the public entry points (so a Java
caller or a dynamic-feature boundary cannot have them renamed) and suppresses the compile-only
annotation warnings that Tink, via `androidx.security-crypto`, would otherwise turn into failures in
*your* release build. The SDK itself uses no reflection and no serialization framework.

## Accessibility

TalkBack, Switch Access and gesture-navigation assistance generate synthetic-looking events on
behalf of a real person. When an accessibility service is driving input, TouchGuard requires 3× more
gestures and dampens confidence, so such sessions resolve to `UNKNOWN` rather than to an accusation.
`TouchGuardResult.accessibilityActive` tells you it happened. Do not treat that flag as risk.

## Debugging an unexpected verdict

```kotlin
TouchGuard.initialize(this, TouchGuardConfig(debugLogging = true))
val snapshot = TouchGuard.debugSnapshot() ?: return
Log.d("TG", "score=${snapshot.rawScore} → ${snapshot.result.automationScore}")
snapshot.signals.forEach { (name, s) -> Log.d("TG", "$name = ${s.value} (${s.availability})") }
snapshot.details["timing"]?.forEach { (k, v) -> Log.d("TG", "  timing.$k = $v") }
```

`rawScore` is the fused score *before* the corroboration gate; `result.automationScore` is after. A
large gap between them means one signal fired alone and the gate correctly refused to escalate it.
`debugSnapshot()` returns `null` unless `debugLogging` is on — behavioral detail is a development
affordance, not something to leave reachable in a shipped app.

The sample app (`android-sdk/sample-app`) is a live dashboard of all of this: verdict, score,
confidence, every signal with its availability, and gesture-type counts, updating as you touch the
screen. It is the fastest way to see what your own gestures score.

## Building and testing this repository

There is no standalone JDK on the reference machine, so the build uses Android Studio's bundled
JetBrains Runtime. `gradle.properties` pins `org.gradle.java.home`, but that configures the Gradle
**daemon** only — the launcher script still needs `JAVA_HOME`, so export it for every invocation:

```bash
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
cd android-sdk

./gradlew :touchguard-core:test :touchguard:testDebugUnitTest   # engine + parity + platform layer
./gradlew :sample-app:assembleDebug
./gradlew :touchguard-core:test --tests '*PerformanceTest*'      # the budget in docs/performance.md
```

`:touchguard-core` is pure Kotlin/JVM — no `android.*` import may ever appear in it. That is what
lets the entire detection engine be tested on a laptop with no emulator, and what lets the Swift
port be held to the same numbers (±0.001) against `shared/test-vectors`. Both modules build with
`explicitApi()` and `allWarningsAsErrors`.

## Releasing

Both published modules take their coordinates and version from the root build file, so they cannot
be released against each other at mismatched versions — they share an engine ABI, and a mismatch is
a runtime failure rather than a build error.

```bash
# bump touchguard.version in android-sdk/gradle.properties, then:
./gradlew :touchguard-core:publishToMavenLocal :touchguard:publishToMavenLocal
find ~/.m2/repository/com/touchguard -type f      # AAR/JAR + sources + POM + Gradle metadata
```

Publishing to a real repository is opt-in and credential-free at rest: define
`touchguard.publish.url`, `touchguard.publish.user` and `touchguard.publish.password` in the CI
environment (`ORG_GRADLE_PROJECT_…`) and a `release` repository appears. No credential belongs in a
file in this repository — the rule that keeps secrets out of the SDK applies to the release pipeline
as well. Maven Central additionally requires GPG signing and javadoc jars; add the `signing` plugin
in CI where the key lives.

## Do not do this

- **Do not block a user on `AUTOMATION` alone.** The client runs on hardware an attacker controls
  and can be patched. Combine it with server-side evidence — see
  [`docs/threat-model.md`](threat-model.md), T12 and T13.
- **Do not describe this as 100 % bot detection.** It is not, and
  [`docs/threat-model.md`](threat-model.md) states which threats cannot be honestly claimed.
- **Do not treat `UNKNOWN` or `accessibilityActive` as risk.**
- **Do not pass an email, phone number or name as `userId`.**
- **Do not call `getResult()` in a tight loop expecting fresh analysis.** It returns the last
  computed verdict; analysis is throttled to once per 250 ms by design. Use `evaluateAction()` when
  you need an answer about the touch happening right now.
