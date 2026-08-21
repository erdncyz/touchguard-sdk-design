# TouchGuard

On-device human vs. automation detection for Android and iOS, based on touch and gesture behavior.

TouchGuard observes how the screen is touched — rhythm, press duration, path shape, velocity
profile, repetition — and classifies the session as `HUMAN`, `AUTOMATION` or `UNKNOWN`. It
attributes that verdict to a user, an app installation, a device and a session, and it does so
without collecting a single identifier that could be used to fingerprint a person.

```kotlin
TouchGuard.initialize(applicationContext)
TouchGuard.setUserId("usr_f298ab029")
TouchGuard.start()

when (TouchGuard.getClassification()) {
    HUMAN      -> proceed()
    AUTOMATION -> raiseRiskScore()   // never the sole authority — see below
    UNKNOWN    -> proceed()          // UNKNOWN is not guilt
}
```

```swift
TouchGuard.shared.initialize()
TouchGuard.shared.setUserId("usr_f298ab029")
TouchGuard.shared.start()

let result = TouchGuard.shared.getResult()
```

That is the whole integration. No view subclassing, no per-screen wiring, no permissions.

## Read this before using it

**TouchGuard does not claim 100 % bot detection, and you should not describe it that way.** Of the
13 threats in [`docs/threat-model.md`](docs/threat-model.md), 6 are detected strongly, 2 partially,
1 is suppressed by deliberate policy, and 3 cannot be honestly claimed by any in-process client
library — including a patched SDK, which by definition cannot vouch for itself.

The client runs on hardware an attacker controls. Treat the classification as **one input to a
server-side risk decision**, never as the sole authority for a security-critical action. Ship the
score, not just the label, and combine it with what your backend already knows.

Also read: this is **not** a fingerprinting or user-surveillance tool. It reads no IMEI, no MAC
address, no advertising ID, no hardware serial, no `ANDROID_ID`, no `identifierForVendor`, no
location, no contacts, no clipboard. See [`docs/privacy.md`](docs/privacy.md).

## Design priorities

1. **Lowest possible false-positive rate.** Calling a real user a bot is worse than missing a bot.
   Measured across the guard suite: **zero false positives**, worst human score 0.207 against a
   `HUMAN` threshold of 0.30. Where detection and false-positive safety conflict, this repo records
   the miss instead of trading it away — see the `bot-jittered-taps` known miss at 0.730.
2. **Accessibility users are never bots.** TalkBack, Switch Access, VoiceOver, Switch Control and
   AssistiveTouch produce synthetic events by design. TouchGuard requires 3× more evidence and
   dampens confidence, yielding `UNKNOWN` rather than an accusation.
3. **Privacy by construction.** Raw coordinates, pressure and gesture paths never touch disk and
   never leave the device, in any mode. Only aggregate scores are transmittable, and only if you
   opt in.
4. **Never decide on one touch, or one signal.** Minimum 10 gestures; at least 2 independent
   signals must corroborate before `AUTOMATION` is mathematically reachable.
5. **Local-first.** V1 works fully offline. Remote reporting is opt-in and has no default endpoint.

## Repository

```
shared/            normative detection spec, JSON Schemas, cross-platform test vectors
android-sdk/       :touchguard-core (pure Kotlin/JVM) · :touchguard (Android) · sample-app
ios-sdk/           TouchGuardCore (pure Swift) · TouchGuard (UIKit) · ExampleApp
backend/           optional FastAPI + PostgreSQL aggregate store, with an operator console
docs/              architecture · detection · privacy · threat-model · android · ios · backend · performance
```

The detection engine is written twice, natively, with no platform imports — which is what makes it
testable on a laptop with no emulator and no simulator, and what lets both platforms be held to
identical numbers (±0.001) against the shared vectors.

## Documentation

| Document | Contents |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | layers, data flow, identity model, session model, public API, testing strategy, milestones |
| [`docs/detection.md`](docs/detection.md) | how the five signals work, in prose, with the calibration baseline |
| [`shared/detection-spec.md`](shared/detection-spec.md) | **normative**: every formula, weight, threshold and tolerance |
| [`docs/privacy.md`](docs/privacy.md) | what is never collected, what is, and why |
| [`docs/threat-model.md`](docs/threat-model.md) | 13 threats, each with detection limitations stated plainly |
| [`docs/android.md`](docs/android.md) | **integration guide**: dependency, API, config, R8, publishing, "do not do this" |
| [`docs/ios.md`](docs/ios.md) | **integration guide**: SPM, API, config, keychain, how touches are observed |
| [`docs/backend.md`](docs/backend.md) | data model, API, HMAC/replay/rate-limit design |
| [`docs/performance.md`](docs/performance.md) | measured per-sample and per-analysis cost, with the budgets asserted in tests |
| [`docs/hardening.md`](docs/hardening.md) | security review: every claim, how it is enforced, how it was checked — and the two defects it found |

## Status

| Milestone | Contents | State |
|---|---|---|
| **M0** | detection spec, 3 JSON Schemas, 19 test vectors, reference oracle, 5 design docs | **complete** |
| **M1** | Android: `touchguard-core` → `touchguard` → sample app | **complete** |
| **M2** | iOS: `TouchGuardCore` → `TouchGuard` → example app | **complete** |
| **M3** | backend: FastAPI, Alembic, HMAC, Docker Compose, 119 tests on SQLite **and** PostgreSQL 16 | **complete** |
| **M4** | integration guides, Maven publishing, measured performance, hardening pass | **complete** |

Every milestone was verified by running it, not by reading it: the numbers below are from this
machine (Apple M4, macOS 26.6.2).

### Verifying all of it today

```bash
# shared — the spec oracle and the release gate
cd shared/tools
python3 probe.py                # calibration workbench: every scenario's signals and scores
python3 gen_vectors.py --check  # vectors still match the reference engine
python3 validate.py             # schema validation + the false-positive release gate  → 19 valid

# Android — no standalone JDK here, so use Android Studio's JBR for the launcher too
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
cd android-sdk
./gradlew :touchguard-core:test :touchguard:testDebugUnitTest   # → 74 tests (34 engine + 40 platform)
./gradlew :sample-app:assembleDebug
./gradlew :touchguard-core:publishToMavenLocal :touchguard:publishToMavenLocal

# iOS — runs on macOS with no simulator, because the engine imports nothing but the stdlib
cd ios-sdk && swift test                                    # → 89 tests
xcodebuild -scheme TouchGuard -destination 'generic/platform=iOS Simulator' build

# backend — compose file is at the repository root
docker compose run --rm api pytest -q                        # → 119 tests

# and to look at it: seed a plausible fleet, then open the operator console
docker compose up -d api
docker compose run --rm api python tools/seed_demo.py --url http://api:8000
open localhost:8000/ui                                       # key: dev-operator-key
```

`shared/tools/` is a **specification oracle** used to generate the vectors' expected values from
the spec rather than from whichever implementation happened to be written first. It is not shipped
and is not a third supported implementation.

## Installing

```kotlin
// Android — see docs/android.md
implementation("com.touchguard:touchguard:1.0.0")
```

```swift
// iOS — see docs/ios.md
.package(url: "https://github.com/touchguard/touchguard.git", from: "1.0.0")
```

## Requirements

- Android: minSdk 24, compileSdk 36, JVM 17. Dependencies: `kotlinx-coroutines`,
  `androidx.security-crypto`. Zero permissions — the library manifest declares none, which you can
  verify in your own merged manifest.
- iOS: 14+, SPM, Swift 6 language mode. Public UIKit API only — no private API, no `sendEvent`
  swizzling, no `Info.plist` entry.
- Backend (optional): Docker; Python 3.12 in-container.

## Cost

Per touch sample on the UI thread: **0.036 µs** and 139 bytes on Android, **0.041 µs** on iOS
(release). A full analysis over the 100-gesture history: **p50 0.5 ms**, off the UI thread, throttled
to 4 Hz. Total RAM held: **104 KiB**, which is also the entire raw-data exposure of the SDK. Details
and how to re-measure: [`docs/performance.md`](docs/performance.md).

## License

Apache-2.0. See [`LICENSE`](LICENSE).

The `threathunterX/gesture-fingerprint` project was reviewed as a **conceptual reference only** —
no code was copied, and the implementation here is a clean native one. Attribution details are in
Appendix C of `shared/detection-spec.md`.
