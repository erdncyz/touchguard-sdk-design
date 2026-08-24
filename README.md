# TouchGuard

*[Türkçe](README.tr.md)*

On-device human vs. automation detection for Android and iOS, based on touch and gesture behavior.
It classifies a session as `HUMAN`, `AUTOMATION` or `UNKNOWN`, works fully offline, and collects no
identifier that could fingerprint a person.

> Treat the verdict as **one input to a server-side risk decision**, never as the sole authority.
> `UNKNOWN` means "no evidence", not suspicion. Details:
> [`docs/threat-model.md`](docs/threat-model.md) · [`docs/privacy.md`](docs/privacy.md).

---

## 1. Android integration

```kotlin
// build.gradle.kts
implementation("com.touchguard:touchguard:1.0.0")
```

```kotlin
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        TouchGuard.initialize(this)   // idempotent
        TouchGuard.start()
    }
}
```

That is the whole wiring: no view subclassing, no per-screen code, no permission.

```kotlin
// on login / logout — pass an opaque id, never an e-mail, phone or name
TouchGuard.setUserId("usr_f298ab029")
TouchGuard.clearUser()

// wherever a decision is made
when (TouchGuard.getClassification()) {
    TouchClassification.HUMAN      -> proceed()
    TouchClassification.AUTOMATION -> raiseRiskScore()
    TouchClassification.UNKNOWN    -> proceed()
}

// for the tap being decided right now (synchronous, ~0.35 ms)
val result = TouchGuard.evaluateAction("PAYMENT_CONFIRM")
```

Optional configuration — defaults are the calibrated ones; change them only with the false-positive
suite in front of you:

```kotlin
TouchGuard.initialize(
    this,
    TouchGuardConfig(
        detection = DetectionConfig(minimumGestures = 3, humanThreshold = 0.30, automationThreshold = 0.75),
        privacyMode = PrivacyMode.STRICT,
        enableRemoteReporting = false,
        debugLogging = false,
    ),
)
```

Full API, R8 notes and the "do not do this" list: [`docs/android.md`](docs/android.md).

## 2. iOS integration

Xcode ▸ **File ▸ Add Package Dependencies…** → `https://github.com/erdncyz/touchguard-sdk-design.git`,
add the `TouchGuard` product. Or in `Package.swift`:

```swift
.package(url: "https://github.com/erdncyz/touchguard-sdk-design.git", from: "1.0.0")
```

```swift
import TouchGuard

@main
struct MyApp: App {
    init() {
        TouchGuard.shared.initialize()   // main thread, at launch
        TouchGuard.shared.start()
    }
    var body: some Scene { WindowGroup { RootView() } }
}
```

No `UIApplication` subclass, no view modifier, no `Info.plist` entry, no permission.

```swift
TouchGuard.shared.setUserId("usr_f298ab029")   // opaque id; clearUser() on logout

switch TouchGuard.shared.getClassification() {
case .human:      proceed()
case .automation: raiseRiskScore()
case .unknown:    proceed()
}

let result = TouchGuard.shared.evaluateAction("PAYMENT_CONFIRM")
```

Full API and keychain behavior: [`docs/ios.md`](docs/ios.md).

## 3. Sending reports (optional)

The SDK ships no HTTP client and no endpoint — a credential inside an app binary is a credential an
attacker has. Inject your own authenticated networking:

```kotlin
TouchGuard.setTransport(object : TelemetryTransport {
    override suspend fun send(payload: TelemetryPayload): Boolean = myApiClient.post(payload)
})
```

```swift
TouchGuard.shared.setTransport(myTransport)
```

Both platforms also have an opt-in reference implementation, so signing, throttling, encrypted key
storage and 401-driven key refresh do not have to be rewritten per integration. Each is a separate
artifact — take it and the endpoint is still yours to name, the credential still comes from your
backend:

```swift
import TouchGuardTransport

var configuration = HTTPTelemetryTransport.Configuration(baseURL: URL(string: "https://tg.example.com")!)
let keys = KeychainIngestKeyProvider { installationId in
    try await MyAPI.provisionTouchGuardKey(installationId: installationId)   // your session, your server
}
TouchGuard.shared.setTransport(HTTPTelemetryTransport(configuration, keyProvider: keys))
```

```kotlin
// implementation("com.touchguard:touchguard-transport:1.0.0")
import com.touchguard.transport.*

val keys = CachingIngestKeyProvider(this) { installationId ->
    myApi.provisionTouchGuardKey(installationId)                            // your session, your server
}
TouchGuard.setTransport(
    HttpTelemetryTransport(
        HttpTelemetryTransport.Configuration(baseUrl = "https://tg.example.com"),
        keyProvider = keys,
    ),
)
```

If there is no backend of yours to ask, that closure can `POST /v1/installations/{id}/enroll` on the
collector instead and the app then holds no credential at all — `SelfEnrollment.fetch(baseUrl)` on
Android does exactly that. See [§4](#how-the-app-gets-its-ingest-key) for what it trades away.

An integration that does not take the transport artifact contains no HTTP client and no endpoint at
all.

Only aggregate scores are transmittable. Coordinates, pressure and gesture paths never leave the
device and never touch disk, in any mode.

## 4. Running the backend (optional)

```bash
cp backend/.env.example backend/.env     # development defaults; read the comments before deploying
docker compose up -d api                 # starts Postgres, migrates, serves :8000

curl localhost:8000/healthz              # {"status":"ok"}
open localhost:8000/docs                 # interactive API (non-production only)
open localhost:8000/ui                   # operator console — no key, the URL is enough
```

### Which URL the app should point at

Compose publishes the API on `127.0.0.1:8000`, so the base URL your transport needs depends on where
the client runs. The api container prints this list on startup too (`docker compose logs api`):

| Client | Base URL |
|---|---|
| this machine — `curl`, browser, `/ui` | `http://localhost:8000` |
| Android emulator | `http://10.0.2.2:8000` — the emulator's fixed alias for the host; `localhost` there is the emulated device |
| iOS simulator | `http://localhost:8000` — it shares the host's network |
| real phone on the same Wi-Fi | `http://<this-machine-ip>:8000` — `ipconfig getifaddr en0`, and start with `-f docker-compose.yml -f docker-compose.device.yml` so the port is not bound to loopback |

Cleartext HTTP is for this local rig only: Android needs a debug-manifest
`android:usesCleartextTraffic="true"` to allow it, and a real deployment sets `TG_REQUIRE_HTTPS=true`.

See something in the console:

```bash
docker compose run --rm api python tools/seed_demo.py --url http://api:8000
```

Tests: `docker compose run --rm api pytest -q` → 165 passed.
Note it **empties the compose database**; `docker compose restart api` re-migrates afterwards.

Stop with `docker compose down` (add `-v` to drop the data volume).

### How the app gets its ingest key

Each installation signs its reports with its **own** HMAC key. Your backend mints it, over its own
authenticated session with the app — the mobile app never holds the provisioning credential:

```bash
curl -X POST localhost:8000/v1/installations/<installation-uuid>/key \
     -H 'X-TG-Provisioning-Key: dev-provisioning-key'
# → 201 {"installationId":"…","secret":"…","issuedAt":"…","rotated":false}
```

The secret is shown once; forward it to that one installation, which stores it in the Keychain /
EncryptedSharedPreferences and signs `POST /v1/results` with it. Rotation is immediate and has no
grace period, so call this when an installation has no key or ingest answered 401 — not on every
launch. `DELETE` the same path to revoke. `python -m app.cli issue-key <uuid>` does the same job
from the CLI.

**If you have no backend to do that**, set `TG_SELF_ENROLLMENT_ENABLED=true` (compose already does)
and the app claims its own key from the collector, so a base URL is the entire client configuration:

```bash
curl -X POST localhost:8000/v1/installations/<installation-uuid>/enroll   # no credential
# → 201 {"installationId":"…","secret":"…","issuedAt":"…"}   ·   409 on any later attempt
```

Once per installation, so revoking a key still stops that client. The trade-off is real and worth
reading before you turn it on: an open endpoint cannot tell your app from anyone else who can reach
it, so a signature stops proving the sender was issued its key by you — see
[`docs/backend.md`](docs/backend.md#self-enrollment-when-the-base-url-has-to-be-enough).

Signature scheme, endpoints, data model and retention: [`docs/backend.md`](docs/backend.md).

### Checking that an app's reports actually land

```bash
python3 tools/verify_ios_integration.py           # config → reachability → signed round trip → negative controls
python3 tools/verify_ios_integration.py --watch    # then touch the app; each report prints as it arrives
```

Runs on the host, because most of what breaks is outside the backend: the API published on loopback so
no device can reach it, a base URL left stale by DHCP, ATS, a rotated key. It reads the app's own
config file rather than trusting a value typed twice, prints a `fix:` line for every failure, and
verifies that tampered, replayed, expired, malformed and unsigned requests are all *refused* — so a
green run cannot mean "a backend that accepts anything".

## Requirements

- **Android**: minSdk 24, compileSdk 36, JVM 17. Zero permissions.
- **iOS**: 14+, SPM, Swift 6. Public UIKit API only.
- **Backend** (optional): Docker. Set `TG_ENVIRONMENT=production`, `TG_REQUIRE_HTTPS=true`, a real
  `TG_PROVISIONING_API_KEYS`, and no shared ingest key — the app refuses to boot with a shared key in
  production. Note the read endpoints and `/ui` take no credential: whoever reaches the port reads all
  behavioral history and can erase a user or a device, so bind it to a trusted network or front it
  with a proxy.

## Cost

Per touch sample on the UI thread: **0.036 µs** (Android) / **0.041 µs** (iOS). Full analysis:
**p50 0.5 ms**, off the UI thread, throttled to 4 Hz. Total RAM held: **104 KiB**.

## Documentation

| Document | Contents |
|---|---|
| [`docs/android.md`](docs/android.md) · [`docs/ios.md`](docs/ios.md) | full integration guides |
| [`docs/backend.md`](docs/backend.md) | data model, API, HMAC/replay/rate-limit design |
| [`docs/detection.md`](docs/detection.md) · [`shared/detection-spec.md`](shared/detection-spec.md) | how the five signals work · every formula and threshold |
| [`docs/privacy.md`](docs/privacy.md) · [`docs/threat-model.md`](docs/threat-model.md) | what is never collected · 13 threats and their limits |
| [`docs/architecture.md`](docs/architecture.md) · [`docs/performance.md`](docs/performance.md) · [`docs/hardening.md`](docs/hardening.md) | layers and data flow · measured cost · security review |
| [`docs/measurement-harness.md`](docs/measurement-harness.md) | driving a real iPhone with injected taps and reading what UIKit reported |

Building and testing this repository from source: [`docs/android.md`](docs/android.md#building-and-testing-this-repository)
and [`docs/ios.md`](docs/ios.md).

## License

Apache-2.0. See [`LICENSE`](LICENSE). The `threathunterX/gesture-fingerprint` project was reviewed as
a conceptual reference only — no code was copied; see Appendix C of `shared/detection-spec.md`.
