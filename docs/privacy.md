# TouchGuard Privacy Design

**This project's purpose is not fingerprinting and not user surveillance.** It answers one
question — *did this session's interaction behave like a human or like automation?* — and it is
built so that it cannot answer any other question about the person holding the phone.

That is a design constraint, not a policy statement: the data needed to identify a human being
is never read, so it cannot be leaked, subpoenaed, or repurposed later.

## Never collected

None of the following is read by default, and none of it is read in any privacy mode. There is
no configuration flag that turns any of it on.

| Category | Fields |
|---|---|
| Telephony | IMEI, IMSI, SIM serial number, phone number, carrier subscriber id |
| Network | MAC address, Wi-Fi SSID/BSSID, Bluetooth name or address, IP-derived identity |
| Advertising | Google Advertising ID, IDFA, App Set ID |
| Hardware | serial number, `Build.getSerial()`, hardware-derived hashes |
| OS identifiers | `Settings.Secure.ANDROID_ID`, iOS `identifierForVendor` |
| Personal content | contacts, clipboard, photos, media, SMS, call history, installed-app list, accounts |
| Location | GPS coordinates, coarse location, geocoding |
| Biometrics | fingerprint/face template data |

`identifierForVendor` and `ANDROID_ID` deserve the explicit mention because they are the
convenient choice, and both survive what a user would reasonably expect to be a reset. Using
either would turn `installationId` into a device identity.

The absence is enforced in three places, so it survives future edits by someone who has not read
this file:

1. `shared/schemas/result.schema.json` and `telemetry.schema.json` declare
   `additionalProperties: false` and carry `$comment` blocks naming the forbidden fields.
2. The Android module requests no permissions beyond none — `READ_PHONE_STATE`,
   `ACCESS_FINE_LOCATION`, `ACCESS_WIFI_STATE` are not in the manifest, which makes several of
   the fields above unreadable regardless of code.
3. Integration review: any PR adding a permission or a device identifier must justify it against
   this table.

## Collected, and why

### Identifiers

| Field | Value | Why it is not identifying |
|---|---|---|
| `userId` | opaque string, **supplied by the host app** | The SDK does not know or derive it; it means nothing outside the host's own system |
| `installationId` | random UUIDv4 generated on first run | Carries no device information; changes on reinstall |
| `sessionId` | random UUIDv4 | Memory only, one session |

`userId` must be an internal opaque id (`usr_f298ab029`), not an email address, phone number or
name. The SDK cannot verify that — it is stated in the integration guide and in the schema — but
the SDK never *generates* an identity of its own, so the only identity present is one the host
already had.

### Device facts

Model, manufacturer, OS version, screen size and density, and coarse emulator/rooted/accessibility
booleans. These are needed for detection to be correct rather than for identification: a
threshold on "swipe was 0.4 screen-diagonals long" is meaningless without the screen diagonal,
and pressure signals are only interpretable given whether the device reports pressure at all.

This set is intentionally low-entropy. "Samsung SM-G991B, Android 14, 1080×2400 @ 2.625" describes
tens of millions of devices. It does not, on its own or combined, single out a person.

`isEmulator` is recorded as **environment context and never contributes to the automation score.**
Running in an emulator is a legitimate thing for a developer, a QA engineer, or a person using an
Android-on-desktop product to do.

## Raw touch data never leaves memory

This is the strongest single guarantee in the design.

```
UITouch / MotionEvent
   → TouchSample { t, x, y, pressure, size }     bounded in-memory ring buffer
   → Gesture     { duration, length, velocity stats, resampled shape }
   → 5 signals   { 0.0 – 1.0 }
   → automationScore, confidence                 ← only this crosses any boundary
```

- Raw `x`, `y`, pressure values and gesture paths are **never written to disk** — no file, no
  database, no `SharedPreferences`, no log statement, no crash-report attachment.
- They are **never sent to a backend**, in any privacy mode.
- They live in a ring buffer bounded by `maxGestureHistory` (default 100 gestures) and are
  overwritten as new gestures arrive. Nothing accumulates.
- They are discarded on `stop()`, on `resetSession()`, on user change, and on process death.

`grep`ping the transport payload for `"x"` returning nothing is a test, not a promise.

## Privacy modes

| Mode | Transmitted |
|---|---|
| **`STRICT`** *(default)* | `classification`, `automationScore`, `confidence`, `gestureCount`, `gestureTypes`, per-signal risk values + availability, device whitelist, the three identifiers |
| `BALANCED` | the above plus non-invertible aggregate features (e.g. interval CV, path-efficiency median) |
| `OFF` | nothing; local-only operation |

`STRICT` is the production default and is what the shipped sample apps use. `BALANCED` adds
statistical summaries only — a coefficient of variation cannot be inverted into a gesture path.

Even in `BALANCED`, the following are absent from the wire format by construction, as enumerated
in the telemetry schema's `$comment`: raw or normalized coordinates, pressure sample arrays,
trajectories, and per-gesture timestamps.

## Local-first

V1 works fully offline. Detection is entirely on-device; no network call is required to obtain a
classification, and remote reporting is **opt-in** (`enableRemoteReporting = false` by default).
An integrator who never enables it has a functioning SDK that transmits nothing, ever.

There is no bundled analytics endpoint and no default host. The transport is an interface the
host implements against its own backend, with its own auth. No secret is embedded in the SDK.

## Data retention

On-device: nothing persists except the `installationId` UUID. Gesture history is memory-bounded
and session-scoped.

Backend (if the integrator runs one): the reference implementation stores aggregate results with
a configurable retention window, and `DELETE /v1/users/{id}` cascades to installations, sessions
and results — a deletion primitive for GDPR/KVKK erasure requests. Because the SDK holds nothing
but a random UUID, honoring "delete my data" is a server-side operation plus an app reinstall.

## What a user can do

- **Reinstall the app** → new `installationId`. Prior behavioral history is unlinkable.
- **Log out** → `userId` becomes `null`, session ends, history is cleared.
- **Deny nothing** → there are no permissions to grant, so there is nothing to revoke; the SDK
  operates within what the app can already see about its own UI.

## Accessibility

Users of TalkBack, Switch Access, Voice Access, VoiceOver, Switch Control and AssistiveTouch
produce touch events that are synthetic by design — that is what the assistive service is for.
Treating them as bots would exclude disabled users from the app, which is both a discrimination
problem and a correctness bug.

TouchGuard requires 3× more gestures before it will classify at all when an assistive service is
active, and reduces `confidence` by a factor of 0.6. The damping deliberately lands on
*confidence*, not on the score: suppressing the score would silently relabel these sessions as
`HUMAN`, a claim the engine has not earned. Lowering confidence produces `UNKNOWN`, which is the
honest answer, and `UNKNOWN` must never be treated as guilt by the host app.

## Honest limitations

- The SDK cannot prevent an integrator from passing an email address as `userId`. It can only
  refuse to derive one itself, and say so in the docs.
- Aggregate scores keyed by a stable per-installation UUID are still *linkable within one app*.
  That is the intended function — session-to-session comparison — and it is why the id is
  app-scoped, non-hardware-derived, and reset by reinstall.
- A modified client can send whatever it wants. Privacy guarantees describe the shipped SDK's
  behavior, not an attacker's.
