# TouchGuard Architecture

TouchGuard classifies touch interaction as `HUMAN`, `AUTOMATION` or `UNKNOWN` on-device, and
attributes that verdict to a user, an app installation, a device and a session — without
fingerprinting anyone.

## Design deliverable index

The 22 design artifacts requested before implementation, and where each lives:

| # | Deliverable | Location |
|---|---|---|
| 1 | General architecture | this document, [Layers](#layers) |
| 2 | Repository structure | this document, [Repository](#repository) |
| 3 | Android SDK API | this document, [Android API](#android-api) |
| 4 | iOS SDK API | this document, [iOS API](#ios-api) |
| 5 | User identification model | this document, [Identity](#identity) |
| 6 | Installation identification model | this document, [Identity](#identity) |
| 7 | Session model | this document, [Sessions](#sessions) |
| 8 | DeviceInfo model | `shared/schemas/result.schema.json`, `$defs/deviceInfo` |
| 9 | Device info compatibility matrix | `shared/detection-spec.md` §11 |
| 10 | Touch feature compatibility matrix | `shared/detection-spec.md` §10 |
| 11 | Gesture model | `shared/detection-spec.md` §2.2 |
| 12 | Feature extraction model | `shared/detection-spec.md` §5 |
| 13 | Internal automation score model | `shared/detection-spec.md` §6 |
| 14 | Confidence model | `shared/detection-spec.md` §7 |
| 15 | Classification model | `shared/detection-spec.md` §8 |
| 16 | False-positive strategy | `docs/detection.md`, `shared/detection-spec.md` §6.1 + App. B |
| 17 | Privacy strategy | `docs/privacy.md` |
| 18 | Backend data model | `docs/backend.md` |
| 19 | API schema | `shared/schemas/telemetry.schema.json`, `docs/backend.md` |
| 20 | Threat model | `docs/threat-model.md` |
| 21 | Unit testing strategy | this document, [Testing](#testing) |
| 22 | V1 implementation plan | this document, [Milestones](#milestones) |

## Layers

```
          ┌─────────────────────── host application ───────────────────────┐
          │  TouchGuard.initialize / setUserId / start / getClassification │
          └────────────────────────────┬───────────────────────────────────┘
                                       │  public facade (fail-safe boundary)
   ┌───────────────────────────────────┴──────────────────────────────────┐
   │ platform shell        :touchguard  /  TouchGuard                      │
   │  • touch collector      MotionEvent        UITouch                    │
   │  • installation store   EncryptedSharedPrefs  Keychain                │
   │  • session manager      lifecycle callbacks   scene notifications     │
   │  • device info          Build / WindowMetrics  UIDevice / UIScreen     │
   │  • accessibility probe  AccessibilityManager   UIAccessibility         │
   │  • analyzer             coroutine + StateFlow  actor + AsyncStream     │
   │  • transport (opt-in)   interface, no secrets, host-supplied auth      │
   └───────────────────────────────────┬──────────────────────────────────┘
                                       │  TouchSample (platform-neutral)
   ┌───────────────────────────────────┴──────────────────────────────────┐
   │ pure core   :touchguard-core  /  TouchGuardCore                       │
   │  gesture builder → feature extraction → 5 signals → fusion + gate     │
   │                  → confidence → classifier                            │
   │  no android.*, no UIKit, no I/O, no clock, no randomness              │
   └───────────────────────────────────────────────────────────────────────┘
```

### Why the core is platform-free

The core imports nothing from Android or UIKit, and takes its clock and its randomness as
inputs. Three consequences, in order of importance:

1. **It is testable without a device.** The whole detection engine runs under `./gradlew test`
   and `swift test` on a developer machine or CI box — no emulator, no simulator, no device
   farm. Since ~95 % of the risk logic lives there, that is where the tests belong.
2. **Both platforms can be held to the same numbers.** `shared/test-vectors/` feeds identical
   input to both ports and requires agreement to ±0.001.
3. **It is deterministic.** No wall clock, no `Math.random()`, so a vector that passes today
   passes in a year.

The platform shells stay deliberately thin: convert events, persist an id, observe lifecycle,
report device facts. Anything with arithmetic in it belongs in the core.

## Data flow

```
MotionEvent / UITouch          UI thread: capture only, no arithmetic
        ↓  TouchSample (bounded ring buffer, memory only)
   gesture builder             segment on pointer-down/up, type per spec §2.2
        ↓  Gesture
  feature extraction           background: statistics, similarity, entropy
        ↓  5 signals + availability
   fusion + corroboration gate → automationScore
   confidence (independent)    → confidence
        ↓
   classifier                  → HUMAN | AUTOMATION | UNKNOWN
        ↓
   TouchGuardResult            + userId, installationId, sessionId, deviceInfo
        ↓  (optional, opt-in, aggregate only)
   backend risk engine
```

Touch callbacks do one thing: append a sample to a preallocated ring buffer. Feature
extraction, similarity and scoring run off the UI thread (`Dispatchers.Default` / a Swift
`actor`), because per-pair trajectory comparison over a 20-gesture window is not work for the
main thread.

## Identity

Four distinct identifiers, deliberately kept separate. Conflating device identity with
installation identity is how behavioral analytics becomes surveillance.

| Identity | Origin | Lifetime | Storage |
|---|---|---|---|
| `userId` | **host app supplies it** | until `clearUser()` | memory only — the SDK never persists it |
| `installationId` | random UUIDv4, generated by the SDK | until uninstall | Android `EncryptedSharedPreferences`; iOS Keychain |
| `sessionId` | random UUIDv4 | one session | memory only |
| device facts | read at runtime | not stored | — |

### userId

The host application knows who its users are; the SDK does not, and does not try to infer it.
`setUserId()` takes an **opaque internal identifier** (`usr_f298ab029`), not an email, phone
number or name. The SDK cannot enforce that, so it is stated in the integration docs and the
schema comment; what the SDK *can* do is never derive an identity of its own.

### installationId

A random UUIDv4 answering exactly one question: *is this the same app installation?*

It is **not** derived from IMEI, MAC address, advertising id, hardware serial,
`Settings.Secure.ANDROID_ID`, or — worth stating explicitly because it is the reflex choice —
iOS `identifierForVendor`. `identifierForVendor` is a *cross-app, vendor-scoped device*
identifier that survives reinstall; using it would make the SDK a device-tracking mechanism,
which is precisely what the requirements forbid.

iOS storage uses the Keychain with `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, with
keychain sharing and iCloud sync **off**. That choice is worth being explicit about, because
iOS Keychain items normally survive app deletion, which would let the SDK silently re-identify
a user across uninstall/reinstall. Since the requirements state that a changed installation
identity after reinstall is acceptable and privacy-preferable, the storage is scoped so that
re-identification is not the default. (Keychain persistence across reinstall is
OS-version-dependent; we do not rely on either behavior, and the value carries no meaning
beyond "same installation".)

### Sessions

A session is a contiguous span of interaction. New session on:

- `start()`
- app moving to foreground
- return after `sessionTimeoutMinutes` (default 30) of inactivity
- user change (`setUserId` with a different id, or `clearUser`)
- explicit `resetSession()`

```
USER
├── INSTALLATION A
│   ├── SESSION 1 → HUMAN
│   ├── SESSION 2 → HUMAN
│   └── SESSION 3 → AUTOMATION
└── INSTALLATION B
    ├── SESSION 4 → HUMAN
    └── SESSION 5 → UNKNOWN
```

`resetSession()` issues a new `sessionId`, clears gesture history and risk state, and
**keeps** `installationId`.

On user change the behavioral history is **discarded, not carried over**. User A's gesture
history must never contribute to a verdict about user B — that would be both wrong and unfair.

Anonymous operation is fully supported: `userId` is simply `null`, and installation + session +
device attribution still work.

## Android API

```kotlin
TouchGuard.initialize(context: Context, config: TouchGuardConfig = TouchGuardConfig())
TouchGuard.setUserId(userId: String?)
TouchGuard.clearUser()
TouchGuard.start()
TouchGuard.stop()
TouchGuard.resetSession()
TouchGuard.setContext(context: TouchContext)

TouchGuard.getClassification(): TouchClassification        // HUMAN | AUTOMATION | UNKNOWN
TouchGuard.getResult(): TouchGuardResult
TouchGuard.evaluateAction(action: String): TouchGuardResult
TouchGuard.observeClassification(): Flow<TouchClassification>
TouchGuard.debugSnapshot(): DebugSnapshot?                 // null in release builds
```

```kotlin
data class TouchGuardResult(
    val classification: TouchClassification,
    val userId: String?,
    val installationId: String,
    val sessionId: String,
    val deviceInfo: DeviceInfo,
    val timestamp: Long,
)

enum class TouchClassification { HUMAN, AUTOMATION, UNKNOWN }
```

The complete required integration is three lines, with no view-level wiring:

```kotlin
TouchGuard.initialize(applicationContext)
TouchGuard.setUserId(currentUser.id)
TouchGuard.start()
```

Collection attaches itself through `Application.ActivityLifecycleCallbacks`, wrapping each
Activity's `Window.Callback` to **observe** `dispatchTouchEvent`. Events are passed through
untouched and never consumed — the SDK is a tap on the wire, not a participant.

## iOS API

```swift
TouchGuard.shared.initialize(config: TouchGuardConfig = .init())
TouchGuard.shared.setUserId(_ userId: String?)
TouchGuard.shared.clearUser()
TouchGuard.shared.start()
TouchGuard.shared.stop()
TouchGuard.shared.resetSession()
TouchGuard.shared.setContext(_ context: TouchContext)

TouchGuard.shared.getClassification() -> TouchClassification
TouchGuard.shared.getResult() -> TouchGuardResult
TouchGuard.shared.evaluateAction(_ action: String) -> TouchGuardResult
TouchGuard.shared.classificationUpdates: AsyncStream<TouchClassification>
TouchGuard.shared.debugSnapshot() -> DebugSnapshot?
```

Field names match the Android model wherever the semantics match, so a shared backend sees one
shape.

Collection uses a **passive `UIGestureRecognizer`** installed on each window: it returns `true`
from its touch-delegate hooks, records samples, and never leaves `.possible`, so it cannot
cancel, delay or steal the host app's own gestures. `UIWindow.sendEvent` is *not* swizzled —
method swizzling on a UIKit entry point in a third-party SDK is a stability and
conflict-with-other-SDKs hazard we are not willing to impose on integrators.

## Fail-safe behavior

Every public entry point is wrapped so that an internal failure returns `UNKNOWN` rather than
propagating. A behavioral-analytics SDK must never be the reason a host app crashes; a missing
verdict is recoverable, a crash in someone else's payment flow is not.

Invalid configuration is rejected at `initialize()` by falling back to defaults and reporting
through the debug channel, not by throwing.

## Repository

```
touchguard/
├── shared/
│   ├── detection-spec.md        normative engine specification
│   ├── schemas/                 result, telemetry, test-vector JSON Schemas
│   ├── test-vectors/            19 generated cross-platform vectors
│   └── tools/                   reference engine, generator, validator (not shipped)
├── android-sdk/
│   ├── touchguard-core/         pure Kotlin/JVM engine + JVM tests
│   ├── touchguard/              Android library
│   └── sample-app/              Compose debug dashboard
├── ios-sdk/
│   ├── Sources/TouchGuardCore/  pure Swift engine
│   ├── Sources/TouchGuard/      UIKit collector + facade
│   ├── Tests/                   swift test, incl. parity
│   └── ExampleApp/              SwiftUI sample
├── backend/                     FastAPI + PostgreSQL (optional component)
├── docs/
└── docker-compose.yml  README.md  LICENSE
```

## Testing

| Layer | Tool | Runs without a device |
|---|---|---|
| core engine | JUnit / XCTest | yes |
| cross-platform parity | shared vectors in both suites | yes |
| false-positive gate | 8 guard vectors, both suites + `validate.py` | yes |
| identity/session logic | JUnit (Robolectric-free) / XCTest | yes |
| collector translation | small fixture-driven unit tests | yes |
| backend | pytest, SQLite + Postgres | Docker |

Behavioral scenarios covered: human taps and swipes, fixed-interval bots, randomized bots,
linear swipes, record/replay, repeated same-button pressing, fast human users, metronomic human
users, repeated scrolling, pressure unavailable, device info unavailable, sparse sampling,
cancelled gestures, anonymous users, login, logout, user change, session reset, installation
persistence.

Identity assertions: `installationId` persists across restarts; `sessionId` changes after reset
and after user change; `userId` is `null` after logout while `installationId` is unchanged;
anonymous sessions function; no identifier is derived from device hardware.

The **false-positive suite is a release gate**: if a guard vector classifies as `AUTOMATION`,
the change is rejected regardless of how much detection it adds.

## Milestones

- **M0 — spec & schemas** *(complete)*: normative detection spec, JSON Schemas, 19 generated
  vectors, reference oracle, architecture/privacy/threat/detection docs.
- **M1 — Android**: `touchguard-core`, then the Android shell, then the sample app.
- **M2 — iOS**: `TouchGuardCore` port validated against the same vectors, then the UIKit shell
  and SwiftUI sample.
- **M3 — backend**: FastAPI ingest + query, SQLAlchemy models, Alembic, HMAC/replay/rate limit,
  Docker Compose, pytest.
- **M4 — finishing**: integration guides, Maven/SPM publishing, performance measurement,
  security hardening pass.

## Explicit non-goals

- Not a fingerprinting or user-surveillance system.
- Not a claim of complete bot detection. A modified client can lie; per the requirements, the
  classification is **one input to a backend risk decision**, never the sole authority for a
  security-critical action.
- No private APIs, on either platform.
- No admin panel UI in V1 (the backend exposes the read-only aggregates one would need).
- No ML model in V1; scoring is statistical and inspectable.
