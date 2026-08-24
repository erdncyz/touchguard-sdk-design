# TouchGuard Threat Model

Scope: automation that drives a mobile app's touch interface. Out of scope: network-level bots
that never touch the UI, server-side abuse, and account takeover by a real human.

Two premises govern everything below.

1. **The client is not trusted.** It runs on hardware the attacker controls. Anything the SDK
   computes can be observed, altered, or replaced. A classification is therefore *one signal for
   a backend risk engine* — never the sole authority for a security-critical decision.
2. **False positives are the top-priority failure.** Misclassifying a real user as `AUTOMATION`
   is worse than missing a bot. Where the two conflict, this document records a miss rather than
   trading it for a false positive.

Measured numbers below come from `shared/test-vectors/` via the reference engine
(`shared/tools/probe.py`); default thresholds are `humanThreshold 0.30`,
`automationThreshold 0.75`, `minimumConfidence 0.50`.

## Detection posture summary

| Threat | Detected | Primary signal |
|---|---|---|
| T1 basic auto clicker | **strong** | timing + coordinate + repetition |
| T2 `adb shell input` | **strong** | timing quantization + zero contact area |
| T3 UIAutomator | **strong** | coordinate exact-repeat + timing |
| T4 Appium / WebDriverAgent | **strong** | trajectory + timing |
| T5 Espresso | **strong** | trajectory (instant/linear) |
| T6 XCUITest | **strong** | trajectory + timing |
| T7 accessibility-service automation | **deliberately not** | — (suppressed by design) |
| T8 record / replay | **moderate** | repetition (decisive override) |
| T9 emulator bot | detected as its automation, not as emulator | environment is context only |
| T10 scripted gestures | **strong** | path efficiency + velocity CV |
| T11 human-like randomized automation | **moderate** | timing quantization, uniform hold time (§6.3) |
| T12 runtime hooking (Frida/Xposed) | **not detected** | out of scope for V1 |
| T13 patched SDK | **not detectable client-side** | backend responsibility |

---

## T1 — Basic auto clicker app

Taps a fixed screen position on a fixed timer.

**Detection.** Every dimension collapses at once: inter-touch interval CV ≈ 0, press-duration CV
≈ 0, intervals land exactly on a quantization grid, normalized coordinates repeat within 0.0005
du, spatial entropy ≈ 0. Measured: `bot-fixed-taps` → **AUTOMATION, score 1.000, confidence
0.908**.

**Limitations.** An auto clicker that fires fewer than four gestures per session is never
classified — `UNKNOWN`. Four is where the first behavioral signal has enough input (spec §5);
`minimumGestures` (3) is below that and is not what holds the verdict back. A clicker that adds real per-tap randomization stops
being T1 and becomes T11.

## T2 — `adb shell input tap` / `input swipe`

Shell-injected events, typically in a loop from a host script.

**Detection.** Injected events carry no pressure or contact-area variation, and shell loop
latency quantizes to the sleep granularity. The environment signal contributes only after the
device has *demonstrated in-session* that it can vary pressure/area at all (spec §5.5) — so a
device with no pressure sensor is not accused. `input swipe` also produces exactly-linear paths,
which drives trajectory.

**Limitations.** `adb` requires USB debugging or a network-adb pairing; this is not a mass-scale
attack vector. On devices where pressure is reported as a constant 1.0 by the OS for all touches,
the capability gate correctly withholds the environment signal, removing 0.10 of weight — meaning
detection has to come from timing and trajectory alone. Two-signal corroboration still holds.

## T3 — UIAutomator / `UiDevice.click()`

Coordinate-addressed automation through the Android instrumentation framework.

**Detection.** UIAutomator clicks element centres, producing exact coordinate repeats and near-zero
spatial entropy, with framework-uniform press durations.

**Limitations.** UIAutomator requires an instrumentation context, so it does not apply to a
production app on a stock device. Its behavior is nearly identical to T7 (accessibility
automation) at the event level; where the two are ambiguous, the accessibility-safety rule wins
and the result is `UNKNOWN`. This is a deliberate asymmetry: the cost of misjudging a disabled
user exceeds the cost of missing an instrumented test harness.

## T4 — Appium / WebDriverAgent

Cross-platform automation driving both platforms via `TouchAction` / W3C actions.

**Detection.** Synthesized swipes are geometrically ideal — path efficiency saturates the 0.97–1.00
risk ramp, where human swipes sit below it — and velocity is constant rather than ease-in/ease-out.
Combined with
grid-quantized inter-action delays from the driver's protocol round-trips.

**Limitations.** Appium can interpolate a recorded human path point-by-point, at which point it
becomes T8. `pointerMove` sequences with per-point pauses can also produce human-plausible
velocity profiles if the script author does the work; detection then rests on repetition across
gestures.

## T5 — Espresso

In-process Android UI tests.

**Detection.** `ViewActions.click()` produces a down/up pair with no MOVE samples and a fixed
duration; `swipeLeft()` produces a straight line at constant velocity. Trajectory and timing both
saturate.

**Limitations.** Espresso runs in a test APK with an instrumentation runner. It is a
development-time concern, not a production attack. It is listed because a fraud tester will reach
for it first, and the SDK must not silently pass it.

## T6 — XCUITest

Apple's UI test framework.

**Detection.** `XCUIElement.tap()` yields fixed-duration taps at element centres;
`press(forDuration:thenDragTo:)` yields linear interpolation. Same signature as T5.

**Limitations.** XCUITest cannot attach to an App Store build on a non-jailbroken device without
the developer's signing identity, so its real-world reach is limited to the developer's own
builds.

## T7 — Accessibility-service automation

TalkBack, Switch Access, Voice Access, VoiceOver, Switch Control, AssistiveTouch — and, on
Android, third-party automation apps that use the accessibility API.

**Detection: intentionally suppressed.** When an assistive service is active, TouchGuard raises
`effectiveMinimumGestures` 3× and multiplies confidence by 0.5. Measured:
`fp-accessibility-user` → **UNKNOWN, score 0.305, confidence 0.376** — below
`minimumConfidence`, so the classifier declines to decide. The factor is pinned at or below
`minimumConfidence` on purpose, so that damped confidence can never clear the floor however
clean the input looks.

The suppression is not confidence alone. The §6.3 fixed-hold override is explicitly excluded when
an assistive service is active, because that override's premise — no *hand* holds a tap this
uniformly — is measurably false here: `fp-accessibility-user` reads `durationCv = 0.0000`, the
single hardest input the rule faces. Damping confidence would still have handed the host app an
`automationScore` of 0.90 for a VoiceOver user, and host apps read that number directly. So the
protection now runs three deep: raised gesture floor, halved confidence, and an override that
does not fire at all.

**Limitations, stated plainly.** This is a real and knowingly accepted gap. An Android automation
app built on `AccessibilityService` produces events that are, at the event level, identical to
those a Switch Access user produces — because they use the same OS mechanism. There is no
behavioral feature that separates them, and inventing one would mean deciding against disabled
users. The requirement that accessibility users are never treated as bots is non-negotiable, so
the gap stays. Hosts that need to act on this must do so from server-side signals (velocity of
business actions, account age, device attestation), not from touch behavior.

## T8 — Record and replay

Record a genuinely human gesture once, replay it many times, optionally with small jitter.

**Detection.** This is the interesting case, because timing and trajectory read *honestly human* —
the path really was produced by a person. Measured for `bot-record-replay`: timing 0.297,
trajectory 0.128, repetition 1.000. A weighted mean over those is 0.470, i.e. `UNKNOWN`: the
weighted-mean structure cannot express "one dimension is conclusive."

The fix is a narrowly guarded decisive-evidence override (spec §6.2): when repetition ≥ 0.95 **and**
≥ 60 % of gestures have a near-duplicate partner **and** there are ≥ 12 comparable pairs and ≥ 8
gestures, the score floors at 0.90. Measured result: **AUTOMATION, score 0.900, confidence 0.811**.

Duplicate status is only claimed for *path* gestures, where four independent dimensions (shape
0.40, position 0.25, duration 0.20, velocity 0.15) all had to agree. Two agreeing dimensions — all
a tap pair can offer — is coincidence, not evidence; this is what keeps a human pressing one
button 32 times out of the override.

**Limitations.**
- A replay library large enough that no gesture repeats within the 100-gesture window defeats it.
  Roughly, ≥ 100 distinct recordings with no reuse inside a window.
- The threshold is calibrated against the hardest legitimate lookalike: a human scrolling a feed
  repeatedly. Measured `fp-repeated-scrolling` duplicate-gesture fraction is 0.10 against
  replay's 1.00 — a ~6× margin below the 0.60 threshold. That margin is the safety budget, and it
  is why the threshold is not lower.
- Replay of *tap-only* flows is not caught by the override at all, by construction.

## T9 — Emulator-based bot farm

Bots at scale on emulated devices.

**Detection.** `isEmulator` is recorded as environment context and **contributes zero weight to
the automation score.** Emulator use by itself is not automation: developers, QA engineers, and
users of Android-on-desktop products are all legitimate. What gets detected is the bot's *touch
behavior*, which is normally T1/T10 and scores accordingly.

**Limitations.** Emulator detection is itself unreliable and an arms race; the SDK does a
best-effort check (`Build.FINGERPRINT`, `Build.HARDWARE` patterns; iOS `TARGET_OS_SIMULATOR`) and
reports it as a fact for the backend, not as risk. A well-configured emulator will read as a real
device. A human manually driving an emulator will correctly read as `HUMAN`.

## T10 — Scripted gestures

Programmatic swipes and drags: straight lines, fixed durations, constant velocity.

**Detection.** Path efficiency `straightDistance / pathLength` ≥ 0.97 and near-zero velocity CV;
mean perpendicular deviation from the chord below 2.5 % of the chord. Measured:
`bot-linear-swipes` → **AUTOMATION, score 0.956, confidence 0.865**.

The deviation feature is computed over a 32-point arc-length resampling specifically so it is
invariant to sampling rate — an earlier per-segment curvature formulation was sampling-rate
dependent in the signal-inverting direction, reading a sparsely-sampled human swipe as scripted.
`fp-sparse-sampling` (human swipes delivered as 3 samples each) is the regression guard for that.

**Limitations.** Some genuine human gestures are intrinsically efficient — a fast game flick is
close to a straight line at near-constant speed. `fp-game-player` is the guard vector; the
corroboration gate (≥ 2 independent signals ≥ 0.70) is what keeps a flick-heavy human below the
threshold, since a real flick still carries human timing variance.

## T11 — Human-like randomized automation

The strongest realistic adversary: a script that jitters coordinates, jitters sleeps, and varies
gesture order specifically to defeat behavioral analysis.

**Detection.** Partial. Randomization is usually *uniform*, whereas human variability is
heavy-tailed and autocorrelated; and sleeps are typically drawn from a coarse grid
(`sleep(random.choice([0.1, 0.2, 0.3]))`), which the quantization test catches. Press duration is
frequently left constant because it is an implementation detail the script author never thinks
about — hence `durationCv` carries the largest timing sub-weight (0.35).

**Measured: `bot-jittered-taps` → AUTOMATION, score 0.900, confidence 0.829, via the §6.3
override.** Its *graded* score is 0.730 — 0.020 below `automationThreshold`, and for most of V1's
life this was a documented miss.

It was never tuned away, and it still isn't. Lowering the threshold to 0.72 would have caught it,
but it would also have moved `fp-metronomic-human` (0.207) and `fp-fast-human-tapper` (0.189)
toward the boundary and eroded the margin that keeps real users safe. Given that false positives
are the primary failure mode, that trade was refused. What closed the gap instead was a new piece
of evidence, not a looser boundary: detection spec §6.3 treats a tap hold time with
`durationCv ≤ 0.02` over ≥ 8 taps as decisive on its own. Every false-positive guard score in the
calibration table is byte-identical before and after.

The same override is what catches framework-driven automation that jitters nothing at all —
Appium, XCUITest, UIAutomator driving a real app. That case is *harder* than a jittered bot, not
easier: taps land on different controls so `repetition` is structurally pinned at 0.0, the
intervals are genuine WebDriver round-trip latency, there are no paths so `trajectory` is UNKNOWN,
and a two-sample tap with no force reading leaves `environment` with only `areaCv` — capped at
0.600 when it stands alone (§5.5), so it casts no strong-signal vote. Its graded score is
0.258 — HUMAN — and it *improves* for the attacker as the run lengthens. `bot-appium-taps` pins it
at 0.900 with `strongSignalCount == 0`, which is the proof that the override and not the weighted
mean is what caught it.

The architectural mitigation still stands underneath: the backend receives the **score, not just
the label**, so a risk engine can act on a sub-threshold 0.73 combined with account age, IP
reputation and action velocity, where the SDK alone correctly declines to accuse.

**Limitations.** §6.3 costs the attacker exactly one line: jittering the hold time by ±4 ms lifts
`durationCv` to 0.024 and returns the score to ≈0.205. This is recorded, not hidden — it is the
residual T11 risk, and the reason §6.3 raises the cost of automation rather than ending it. More
broadly, an attacker who samples inter-action delays from a log-normal distribution, varies press
duration, and interpolates recorded paths will not be caught by V1's touch features. This is
the acknowledged ceiling of on-device behavioral analysis. Candidate V2 signals (accelerometer/
gyroscope correlation with touch — a real finger moves the device, an injected event does not) are
documented as out of V1 scope in the detection spec, §11.

## T12 — Runtime hooking (Frida, Xposed, LSPosed)

Hooking the SDK in-process to force a `HUMAN` verdict, or feeding it synthetic samples.

**Detection: none in V1.** Root/jailbreak indicators are reported as environment context only,
with zero score weight. Hook detection is an arms race that a library loses in-process: any check
the SDK performs can be hooked by the same mechanism it is trying to detect, and aggressive
checks produce false positives on legitimately rooted developer devices.

**Mitigation.** Not the SDK's job. Platform attestation — Play Integrity API, Apple App Attest /
DeviceCheck — is the correct control, is server-verified, and is available to the host app.
Integrators needing this guarantee should combine TouchGuard's behavioral score with an
attestation verdict server-side. The SDK deliberately does not duplicate that badly.

## T13 — Patched SDK

Attacker modifies or replaces the SDK binary so it always reports `HUMAN`, or forges telemetry
directly to the ingest endpoint.

**Detection: impossible client-side, by definition.** Code that runs on the attacker's device
cannot vouch for its own integrity. Anti-tamper checks inside the artifact being tampered with
are theatre.

**Backend mitigations, which are the real control:**
- Every result carries an HMAC signature, `timestamp` and `nonce`; the server enforces a replay
  window and rejects reused nonces.
- Per-installation rate limiting.
- Strict schema validation — a forged payload must be well-formed, which constrains it.
- **Absence is suspicious.** An installation that historically reported and then stops, or one
  reporting only `HUMAN` with implausibly uniform confidence, is itself a signal. The server sees
  the distribution; the client cannot forge a plausible one over time.
- No secret is embedded in the SDK. Client secrets are assumed extractable, so the signing key is
  provisioned by the host app's own authenticated backend session — not shipped in the artifact.
- A deployment that instead lets an app enrol itself (`TG_SELF_ENROLLMENT_ENABLED`) keeps the key out
  of the artifact but gives up on authenticating the client: a forger can enrol invented installation
  ids, rate limited, and the mitigations that still bite are the four above plus per-installation
  revocation. Choose it only where there is no backend to vouch for an install — the trade is spelled
  out in [`backend.md`](backend.md#self-enrollment-when-the-base-url-has-to-be-enough).

---

## Aggregate honesty statement

TouchGuard does **not** claim complete bot detection, and no configuration of it should be
described that way to end users or auditors. Of the 13 threats above: 6 are detected strongly, 2
partially, 1 is suppressed by deliberate policy, and 3 are outside what any in-process client
library can honestly claim. The value delivered is a calibrated behavioral score with a measured
false-positive rate of zero across the guard suite — worst human score 0.207 against a
`humanThreshold` of 0.30 — which is a useful input to a risk decision, and nothing more than that.
