# Security hardening review

A pass over the shipped code looking for places where the privacy and security claims in
[`privacy.md`](privacy.md), [`threat-model.md`](threat-model.md) and the specification are asserted
in prose but not enforced in code. Every row below was checked by reading or running the thing it
describes, not by trusting a comment. Two real defects were found and fixed; they are written up in
full at the end rather than quietly folded in.

Reproduce the checks in the "how it was verified" column against the tree; they are all one command
or one file.

## Identity and collected data

| Claim | Enforced by | How it was verified |
|---|---|---|
| No IMEI, IMSI, SIM serial, MAC, SSID, Bluetooth id, phone number, contacts, clipboard, photos, SMS, call log, GPS, advertising id or hardware serial is read (§14) | the APIs are never called | `grep -rniE "getDeviceId\|IMEI\|getSubscriberId\|MacAddress\|getBSSID\|BluetoothAdapter\|ANDROID_ID\|advertisingId\|identifierForVendor\|getSerial\|ClipboardManager\|UIPasteboard\|CNContact\|CLLocation" android-sdk/*/src/main ios-sdk/Sources` → every hit is a comment explaining the absence; zero call sites |
| Zero Android permissions (§14) | `touchguard/src/main/AndroidManifest.xml` declares none | the manifest is a single self-closing `<manifest>` element. A library manifest merges into the host's, so any permission here would silently become one the host requests — an integrator can check their own merged manifest |
| No `Info.plist` entry, no usage-description string on iOS | no permission-gated framework is linked | `Package.swift` has no dependency; the only system frameworks used are Foundation, UIKit and Security |
| `installationId` is a random UUID, not a device value (§7) | `InstallationStore` generates `UUID.randomUUID()` / `UUID().uuidString` | `IdentityTest` asserts generated-once-then-reused and that it survives logout; the generator is injected so the test can prove nothing else feeds it |
| `userId` is host-provided, never derived (§3) | the SDK has no code that reads an account | `setUserId` is the only writer; it warns — **without echoing the value** — when the argument looks like an email address or a phone number |
| No hardware fingerprint is assembled from permitted fields (§15) | `DeviceInfo` is a fixed whitelist | `PrivacyModeTest`; the type has no field capable of carrying an identifier, and the JSON Schema sets `additionalProperties: false` |

## Data at rest

| Claim | Enforced by | How it was verified |
|---|---|---|
| Exactly one value is persisted by the SDK: the installation id (§80) | nothing else has a writer | Android: `AndroidKeyValueStore` is the only `SharedPreferences`/file writer in `:touchguard`. iOS: `InstallationStore` is the only `SecItem*` caller in `TouchGuard` |
| An app that opts into a transport persists one more thing: its own ingest key | `EncryptedPrefsIngestKeyStore` / `KeychainIngestKeyProvider`, in their own item, keyed by installation id | stated rather than glossed, because it is a *credential* at rest and the row above would otherwise read as covering it. Android degrades to memory, never to plaintext, when the keystore is unavailable — the opposite of the identity store's fallback, and for the obvious reason. `IngestKeyProviderTest` covers the lifecycle; neither store is reachable from `:touchguard` |
| Android storage is encrypted | `EncryptedSharedPreferences`, `MasterKey` AES256-GCM, keys AES256-SIV | `InstallationStore.kt`. A keystore failure degrades to a no-backup file and reports `encrypted = false` rather than crashing the host |
| iOS storage is device-bound | `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, `kSecAttrSynchronizable: false`, no sharing group | `InstallationStore.swift`; readable in the background after first unlock, never migrated by a backup restore, never in iCloud Keychain |
| Neither store leaks past uninstall | app-scoped storage on both platforms | uninstall changes identity, which is the intended property (§8) — an identifier surviving uninstall is the tracking this project refuses to do |
| **No raw touch data is written to disk, ever, in any mode (§78, §80)** | there is no disk writer for it | the only persistence API in either SDK is the installation store above. `GestureHistory` is an in-memory ring buffer; `PerformanceTest` bounds it at 104 KiB for the default cap of 100 gestures |

## Data in transit

| Claim | Enforced by | How it was verified |
|---|---|---|
| No coordinate, pressure, timestamp series or path can be transmitted, in any privacy mode (§76–§79) | `TelemetryPayload` has no field that can express them | the type on both platforms; `telemetry.schema.json` sets `additionalProperties: false`, so a server rejects one even if a future edit added it |
| Behavioral aggregates are opt-in | `signals` and `gestureTypeCounts` are populated only in `BALANCED` | `PrivacyModeTest` asserts they are null under `STRICT` |
| No endpoint or credential ships in the SDK (§95) | `TelemetryTransport` has no default implementation | there is no HTTP client in either SDK and no URL constant; the host injects its own authenticated transport. Verified by the secret scan below finding nothing |
| The optional transports add no endpoint and no credential either | both take a base URL and an `IngestKeyProvider` as arguments | `TouchGuardTransport` (SPM product) and `touchguard-transport` (AAR) are separate artifacts an app opts into; neither names a server, and the key arrives from a runtime fetch. `SelfEnrollmentTest` and `HTTPTelemetryTransportTests` both assert the key is never transmitted, only used to sign |
| Reporting is off unless asked for | `enableRemoteReporting = false` | `TouchGuardConfig` on both platforms |
| No hardcoded secret anywhere in the tree | — | `grep -rniE "(secret\|api_key\|password\|token)\s*[:=]\s*\"[^\"]{8,}"` over all Kotlin, Swift, Python, YAML and TOML → no hits outside tests and the dev compose file |

## Backend

| Claim | Enforced by | How it was verified |
|---|---|---|
| HMAC comparison is timing-safe (§94) | `hmac.compare_digest` for the ingest signature and the provisioning key | `app/security.py` |
| HTTPS required by default | `_require_https` middleware; `require_https = True` | `app/main.py:158`. `X-Forwarded-Proto` is honoured only when `trust_forwarded_proto` is set, with the reason (it is client-spoofable) written at the call site. `/healthz` and `/readyz` are exempt so a load balancer can probe over plain HTTP |
| Replay is refused | timestamp window + nonce uniqueness enforced by a DB unique constraint | a validator rejects a configuration where `nonce_ttl_seconds <= replay_window_seconds`, which would be a replay hole; tested |
| Rate limits per installation *and* per IP | token buckets, evicted by a background task | `rate_limit_per_installation_per_minute = 60`, `rate_limit_per_ip_per_minute = 600` |
| Read access takes **no** credential | nothing guards the read router | **This is the deployment's largest deliberate exposure, not an oversight:** whoever can reach the address reads every user's behavioral history and can erase a user or a device, so that `/ui` works from a URL alone. `test_reads_take_no_credential` and `test_erasure_takes_no_credential_either` state it; the mitigation is the network, not the app (bind the port, or front it with a proxy) |
| A fleet-wide shared ingest key cannot reach production | refused at boot **and** per request | `main.py:104` raises at startup if `TG_DEV_SHARED_INGEST_KEY` is set while `environment == "production"`; `security.py:86` returns 401 as well. `environment` defaults to `production`, so relaxing it is explicit |
| Interactive docs are closed in production | `docs_url`/`openapi_url` set to `None` when `is_production` | `main.py:62` |
| Bodies are bounded | `max_body_bytes = 16 KiB` | a telemetry envelope is ~1 KB |
| Client clock is never trusted | server-side `received_at` is stored separately and used for all analytics | `models.py:239` |
| Container does not run as root | `useradd --uid 10001 touchguard` + `USER touchguard` | `backend/Dockerfile:27` |
| No `user_id` in ingest logs | audit line carries the installation id only | `test_the_ingest_log_line_carries_no_user_id`, plus the regression test that Alembic's `fileConfig` no longer disables that logger |

## The operator console (`/ui`)

A browser page that reads behavioral history is worth its own row set. It asks for no credential —
that is the point, and the exposure is stated in the read-access row above; what these rows cover is
everything that still has to hold once the door is open.

| Claim | Enforced by | How it was verified |
|---|---|---|
| The page asks for no credential and holds none | no input, no `sessionStorage`, no `localStorage`, no cookie, and no `X-TG-Operator-Key` anywhere in the script | `test_the_page_asks_for_no_credential` scans the page and the script for all of them; `test_the_page_it_serves_can_actually_read` is the other half — the endpoints behind it answer 200 without one |
| Every write the console can issue is a delete | one `destroy()` primitive, two callers: `DELETE /v1/installations/{id}` and `DELETE /v1/users/{id}` | `test_deletion_is_the_only_write_the_console_can_issue`: the script sets `method:` in exactly one place and its value is `DELETE`; `POST`/`PUT`/`PATCH`/`/v1/results` appear nowhere. Sharing the primitive is what keeps this an equality rather than a count to be raised whenever a button is added |
| Erasing a device cannot re-open its enrollment | `installation_keys` has no foreign key to `installations`, so the key outlives the history | `test_erasing_a_device_does_not_re_open_its_enrollment`: after the delete the key row is still there and `POST …/enroll` still answers `409`. Otherwise, on an open port, deleting a revoked install's history would be a way to have a fresh key minted for it — data deletion must not launder revocation |
| Erasure cannot be triggered by reflex | the button stays disabled until the id is typed out — with no credential in front of the endpoint, this gate is the whole client-side protection | `test_erasure_is_gated_behind_typing_the_id`: no `confirm(`, an exact comparison against the target, and a button that starts disabled. One comparison covers both forms because both are built by `eraseSection`. Driven end to end against the live backend through a DOM shim: wrong id keeps it inert, a wrong-id submit is a no-op |
| The two erasures cannot be confused for each other | each form states its own reach | `test_both_erasures_are_reachable_and_distinguishable`: same red form, very different blast radius — one install versus every device a person signed into — so the device form says its ingest key is kept and the user form says "on every device" |
| An erasure of something unknown is not a silent success | server-side 404, on both paths | `test_erasure_of_something_unknown_is_404_not_a_silent_success`. Nothing else stands in front of either delete — see the read-access row |
| Logged-out traffic is visible, not silently dropped | the console lists *devices* — `GET /v1/installations` — so an anonymous install is a row by default, with no filter to set | `test_the_console_can_see_a_logged_out_install` posts a report with no user id, asserts `/v1/users` is empty (which is what looked like reporting having stopped) and that the installation row is there with `userId: null` and its counts. Rendered end to end against the live backend through a DOM shim. `test_a_users_erasure_leaves_their_device_listed_anonymously` covers the same blind spot with a worse cause |
| The presentation cannot turn context into an accusation | `UNKNOWN` and `isEmulator` are explained in place, and neither borrows the alarm colour | `test_the_detail_view_says_what_unknown_and_emulator_mean`: the page states that `UNKNOWN` means undecided and that an emulator "is never automation by itself", and the emulator badge cannot use the AUTOMATION class. A red `EMULATOR` badge in a security console is read as a verdict in about a second (§50) |
| No number the console draws can be misread as an accusation | it draws verdicts and counts, not scores | `test_the_console_shows_no_number_it_could_colour_as_an_accusation`: `confidence`, `automationScore` and the score-bar helper appear nowhere in the page. Both numbers used to be drawn as bars, and a high confidence — which is *reassuring* — read exactly like a high automation score. The API still returns both; the console is not where they belong |
| Client-supplied strings cannot execute | every node is built with `textContent` | `test_the_console_builds_nodes_without_innerhtml`, plus a CSP with `script-src 'self'` and no `unsafe-inline` — which is why the script and styles are separate files rather than inline |
| Served in every environment | no flag gates the mount | `test_the_console_is_served_in_production_too`. With no credential to withhold, withholding the page would hide a view rather than an access; what matters is who can reach the port |
| History is not left in the browser cache | `Cache-Control: no-store` from the app's own middleware | `test_the_page_is_not_cached_to_disk` |
| It cannot display raw touch data | there is none in the schema to display | `test_the_console_shows_no_raw_touch_data_because_none_exists` checks both the script and an actual `BALANCED` response |
| A renamed read endpoint fails loudly | — | `test_every_endpoint_the_console_fetches_is_a_real_route` extracts the `/v1/...` literals from the script and checks each against the published schema. A 404 inside a `fetch` is a blank column nobody notices |

## Fail-safe behavior (§85)

| Claim | Enforced by | How it was verified |
|---|---|---|
| No SDK error can crash the host app | every public entry point is wrapped; failures return `UNKNOWN` | `TouchGuard.kt` / `TouchGuard.swift`: each public function has a `try`/`catch` that logs and returns a safe value. `initialize` without an `Application` context stays inert instead of throwing |
| A misconfiguration does not throw | out-of-range values fall back to the default for that field and are recorded | `DetectionConfig.validated()`; the substitutions appear in `debugSnapshot().configViolations` |
| Analysis failure does not lose the previous verdict | `Analyzer` returns null and leaves it in place | `AnalyzerTest` |
| The touch path never consumes or mutates a host event | `WindowCallbackWrapper` returns the delegate's answer, always; the iOS recognizer never assigns `state` | the wrapper forwards every `Window.Callback` method; the recognizer additionally sets `cancelsTouchesInView = false` with both `delaysTouches*` flags off |
| No heavy work on the UI thread (§84) | collection appends five doubles; analysis runs on `Dispatchers.Default` / a serial `.utility` queue | measured: **0.036 µs and 139 bytes per sample** — see [`performance.md`](performance.md) |

## False-positive and accessibility gates

These are security properties too: the worst outcome this SDK can produce is not a missed bot, it is
a real person refused service.

| Claim | Enforced by | How it was verified |
|---|---|---|
| `AUTOMATION` is unreachable from a single signal (§43) | corroboration gate: ≥2 signals must each exceed 0.70 | asserted in both engines and in the parity vectors; not reachable by configuration either |
| Accessibility input is never automation (§49) | 3× `minimumGestures` and damped confidence | `fp-accessibility-user` vector on both platforms |
| An emulator is context only (§50) | `environment` signal carries weight 0.0 | the fusion weights; a missing feature also never raises risk (§31) |
| No guard vector is ever `AUTOMATION` | asserted three times independently | `validate.py` (as data), the Kotlin suite, the Swift suite |

## What was actually wrong

### 1. The Android fallback identity store could survive a device transfer

`AndroidKeyValueStore` falls back to unencrypted storage when keystore initialisation fails — which
genuinely happens on some devices, and crashing the host app there would be a worse product. The
fallback wrote to plain `SharedPreferences`.

Auto Backup and device-to-device transfer are enabled by default in host apps and they copy
`shared_prefs`. On the encrypted path a restore is self-limiting: the Keystore master key is
non-exportable, so the restored file cannot be decrypted, the read fails, and a fresh id is minted.
The plaintext fallback had no such protection — the installation id would restore intact onto a new
device and become exactly the cross-device identifier §7 and §8 forbid. iOS was already correct via
`ThisDeviceOnly`; Android was quietly weaker than its own documentation.

Fixed by moving the fallback to `Context.getNoBackupFilesDir()`, the documented location that backup
and restore never touch, and extracting it as `FileKeyValueStore` — no Android type in its signature
— so the path that only runs on broken devices is unit-tested rather than merely reasoned about
(`FileKeyValueStoreTest`, 8 tests including read-back, persistence across store instances, blank-file
handling, an unreadable directory degrading to null, and a key with `..` in it not escaping the
directory).

### 2. The unit-test configuration made the fail-safe paths untestable

Writing that test surfaced a second problem. `android.util.Log` is a stub in the unit-test
`android.jar` and throws `"Method w in android.util.Log not mocked"` by default. Every fail-safe path
in the SDK logs a warning on its way to returning a safe value — so those paths, the ones §85 exists
for, were the only paths a unit test could not enter. Any test that reached one saw an exception from
the test harness rather than the safe value the code actually returns on a device.

Fixed with `testOptions { unitTests.isReturnDefaultValues = true }`, with the reason recorded at the
setting. This is why the review is written up as findings rather than as a checklist: the second
defect was invisible until the first fix demanded a test for an error path.

## Verified state after the pass

```
shared:   19 vectors valid, false-positive gate holds
android:  133 tests (34 engine + 40 platform + 59 transport), 0 failures
ios:      129 tests (1 skipped: the opt-in envelope export), 0 failures; iOS Simulator build succeeds
backend:  165 tests, 0 failures, on SQLite and on real PostgreSQL 16
```

## Known limitations, stated rather than hidden

- **The client can be patched.** A modified SDK can report `HUMAN` unconditionally. No in-process
  library can prove its own integrity, which is why the verdict must be one input to a server-side
  risk decision and never the sole authority (§52; T12/T13 in the threat model).
- **The installation key lives in a table the server can read.** HMAC verification needs the secret
  itself, so it cannot be stored as a one-way hash the way a password is. Treat
  `installation_keys` as credential material: restricted role, encryption at rest, rotate by
  overwriting. Per-installation scoping is what bounds the damage — one leaked key forges one
  installation, not the fleet.
- **Self-enrollment does not authenticate the client, and is off by default.**
  `TG_SELF_ENROLLMENT_ENABLED=true` opens `POST /v1/installations/{id}/enroll`, which mints one key
  per installation id with no credential — the only way an integration whose whole configuration is a
  base URL can hold a per-installation key at all. An open endpoint cannot distinguish the real app
  from anyone who can reach the address, so on such a deployment an ingest signature proves the body
  was not tampered with or replayed and identifies which installation sent it, but not that the sender
  was issued its key by the operator. Bounded rather than unbounded: once per installation (a second
  attempt is `409`, so revocation still stops a client), per-IP rate limited, never a read-back of an
  existing key, and logged at every boot. `tests/test_self_enrollment.py` holds each of those
  properties, including that an enrolled key cannot sign another installation's report and that a
  revoked or provisioned installation cannot be taken over. Deployments with a backend of their own
  should use `TG_PROVISIONING_API_KEYS` instead; the two are alternatives, not layers. Both client
  transports can use it — `SelfEnrollment` on Android, a fetch closure on iOS — and both latch
  themselves off after a `409` or a `503` rather than re-asking once per report interval.
- **The unencrypted fallback is still unencrypted.** It is now unbackupable, which is the property
  that mattered; the value it holds is a random UUID that describes neither the device nor the
  person, so degrading to plaintext degrades no secret.
- **`FileKeyValueStoreTest` cannot prove the directory is excluded from backup.** That is a property
  of the Android platform API, asserted at the call site. Verifying it end to end needs a device and
  `bmgr`, which is outside this repository's test scope.
