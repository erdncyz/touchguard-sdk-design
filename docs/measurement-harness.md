# Measuring injected touches on a real device

Two questions about this SDK cannot be answered on a laptop, and both of them decide numbers in the
detection spec:

1. **Does injected input really hold a tap uniformly on real hardware?** Spec §6.3 treats
   `durationCv ≤ 0.02` over ≥ 8 taps as decisive on its own. That threshold is only defensible
   against a measured margin — if a device's own timestamp resolution smeared the hold time, the
   rule would be dead code.
2. **Does a finger's contact patch vary where an injected event's does not?** `majorRadius` was the
   candidate for an `areaCv` sub-feature. Spec §5.5 forbids adding a signal on a hunch, because a
   wrong guess accuses a real user.

This harness answers the injected half. The finger half needs your hand, and the last section
explains how to do it in the same app so the two are directly comparable. Both have now been run;
[the finger half](#the-finger-half) records what came back and what it changed in the spec —
including a false positive it exposed, which is why `environment` gained the `areaResolved` gate
and the `areaCv` cap in model version 1.3.0.

## Why XCUITest and not Appium

Appium's iOS driver *is* XCUITest. WebDriverAgent is an XCUITest bundle, and
`driver.find_element(...).click` bottoms out in `XCUIElement.tap()`. So the events these tests inject
reach the app through the same path a Ruby Appium suite's do, minus a WebDriver round trip — the
contact shape and the timestamps the app observes are identical, and only the *intervals* differ.
One of the three patterns below adds irregular sleeps specifically to stand in for that latency.

Not needing Appium installed is a side benefit; the point is that the measurement is faithful.

## Running it

```bash
tools/measure_ios_touches.sh
```

That is the whole thing. It finds the first *connected* iPhone or iPad (`available (paired)` and
`unavailable` devices are ones this Mac knows about but cannot reach), builds the example app and
the `MeasureUITests` bundle, runs all three patterns on the device, and prints only the reports.

```bash
tools/measure_ios_touches.sh 5708EFDE-C5CD-5A1A-A0BB-EEB073652DF0   # a specific device
PATTERN=press tools/measure_ios_touches.sh                          # one pattern only
DEVELOPMENT_TEAM=ABCDE12345 tools/measure_ios_touches.sh            # your signing team
```

`PATTERN` is one of `taps`, `press`, `scripted`, `all` (default). Device ids come from
`xcrun devicectl list devices`. The device must be unlocked and must trust this Mac.

The equivalent by hand, if you would rather drive Xcode yourself — the project's committed settings
disable code signing for CI, so signing has to be turned back on at the command line:

```bash
xcodebuild test \
  -project ios-sdk/ExampleApp/ExampleApp.xcodeproj \
  -scheme ExampleApp \
  -destination 'id=<device-id>' \
  -allowProvisioningUpdates \
  CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=YES \
  CODE_SIGN_STYLE=Automatic DEVELOPMENT_TEAM=<your-team>
```

## The three patterns

| `PATTERN` | Test | What it models |
|---|---|---|
| `taps` | `testTwelveDefaultTaps` | `element.click` in Appium: `XCUIElement.tap()`, same point, no explicit duration |
| `press` | `testTwelvePressesWithAFixedDuration` | an explicit-duration tap / `mobile: touchAndHold` |
| `scripted` | `testTwelveTapsAtDistinctCoordinatesWithIrregularSleeps` | **the field case**: distinct controls, irregular WebDriver-latency sleeps |

The third is the one that matters. The first two also saturate `repetition` and `coordinate`, so the
graded path catches them anyway; only the third isolates §6.3.

## Reading the report

Measured on an iPhone 15 Pro Max (`iPhone16,2`), model version 1.2.0:

```
===== distinct coordinates + irregular sleeps x12 =====
contacts         12  (taps 12)
hold durationCv  0.0000   (spec 6.3 fires at <= 0.02)
holds            0.058333 0.058333 0.058333 ...          all twelve identical
smallest hold Δ  0  (every hold identical to the microsecond)
samples per tap  2 2 2 2 2 2 2 2 2 2 2 2
taps with a MOVE 0 of 12
major samples    12 reported of 24 (0 = 'unknown', excluded)
majorRadius      min 25.164  max 25.164  mean 25.164  cv 0.0000
radii per tap    1 1 1 1 1 1 1 1 1 1 1 1   (spec 5.5 areaFlat needs >= 3)
maxPossibleForce 0.000  (0 = no force sensor, pressure is NaN)
verdict          AUTOMATION score=0.900 raw=0.259
fixedHold        true   strong=0
  timing 0.628  repetition 0.000  trajectory unknown
  coordinate 0.000  environment unavailable
```

Line by line, what each one settles:

- **`hold durationCv 0.0000`** and `smallest hold Δ 0`. `tap()` produces exactly `0.058333 s`
  (7/120 s) every single time. An explicit `press(forDuration: 0.1)` is not quite as perfect —
  `durationCv` lands around 0.002 with a sd of ~0.27 ms — but that is still an order of magnitude
  inside the 0.02 threshold. Sub-millisecond deltas in the report also prove the timestamps are
  **not** quantized to the 120 Hz display, which was the plausible worry.
- **`raw 0.259` with `strong=0`.** The graded score reads *human* and no signal is even strong, so
  the corroboration gate of §6.1 would refuse to escalate. The verdict is 0.900 purely because
  `fixedHold` fired. This is the case the override was written for, reproduced on hardware.
- **`repetition 0.000`.** Structural, not a tuning miss: tap pairs compare on position and duration
  only, so the arithmetic ceiling is `0.20/0.45 ≈ 0.444`, below the 0.55 offset. Taps on distinct
  controls can never score above zero here.
- **`samples per tap 2`, `taps with a MOVE 0 of 12`.** An injected tap is a DOWN and an UP and
  nothing between.
- **`radii per tap 1`.** `majorRadius` is reported on DOWN (25.164) and comes back 0 on UP, and 0 is
  UIKit's "unknown" rather than a measurement — which is exactly why the SDK converts it to NaN. One
  usable area sample per gesture, and `areaFlat` needs three. **That is why `environment` reads
  UNAVAILABLE at 1.2.0**, and it is a gate, not a threshold. Under 1.3.0 the same session gains one
  term — `areaCv` over the twelve cross-gesture radii, all of them 25.164, so `cv = 0` and the
  sub-feature saturates. Standing alone it is capped at 0.60 (§5.5), which makes
  `environment = 0.600` and, by arithmetic on the block above,
  `raw = (0.28 × 0.628 + 0.10 × 0.600) / 0.78 = 0.302`. Still no strong signal, still §6.3 doing
  the catching.
- **`maxPossibleForce 0.000`.** No Force Touch hardware on this device, so `touch.force` is a
  constant 0 and the SDK reports pressure as NaN for finger and bot alike. Pressure is not a weak
  signal on modern iPhones; it is an absent one.

## The finger half

The injected numbers only mean something next to a human baseline from the same screen and the same
device. The harness leaves the app installed, so:

1. Open **ExampleApp** on the device. The **Measurement** section is at the top.
2. Press **Reset (finger)** — this clears the trace and rotates the TouchGuard session, so the
   verdict below is about your taps only.
3. Tap **TAP TARGET** about a dozen times by hand, at a normal pace, on different parts of it.
4. Read the same block. The text is selectable.

Three numbers decided what happens next. All three have now been measured — eleven hand taps on the
same iPhone 15 Pro Max, same screen, same build:

```
contacts         11  (taps 11)
hold durationCv  0.2861
samples per tap  2 2 2 2 2 2 2 2 2 2 2
taps with a MOVE 0 of 11
majorRadius      min 12.104  max 24.208  cv 0.3535
radii per tap    1 1 1 1 1 1 1 1 1 1 1
radiusTolerance  6.052
maxPossibleForce 0.000
verdict          HUMAN score=0.161
```

| Number | Finger | Injected | What it settled |
|---|---|---|---|
| `hold durationCv` | 0.2861 | 0.0000 | §6.3's threshold is safe with room to spare: 14.3× above 0.02, and 2.5× looser than the 0.112 the synthetic guard suite puts the human floor at. The threshold stays. |
| `taps with a MOVE` | 0 of 11 | 0 of 12 | Dead as a discriminator. A finger tap is also a DOWN and an UP and nothing between; the idea was never written. |
| `radii per tap` | 1 | 1 | The per-gesture relaxation of `areaFlat` is dead too — a finger reports one radius per tap, not three. **But `majorRadius` across gestures does separate them**: 0.3535 for a hand, exactly 0.0000 for XCUITest. That is what became `areaCv` (§5.5), weighted 0.20. |

**The measurement also caught a false positive, which is the more important result.** With no force
sensor on this device, `areaFlat` was `environment`'s only term, and the report above shows why it
misfired: `majorRadius` is quantized to multiples of ≈ 12.1 pt (`radiusTolerance 6.052`, and the
entire session produced just two values, 12.104 and 24.208). A single gesture therefore sits on one
step and reads `sd == 0` *exactly*, so "the contact patch never changed" was true of a hand.
`environment` climbed to 0.500 and then 1.000 as the hand kept tapping — a live human driven toward
an accusation by an area signal the hardware cannot actually resolve.

The fix is the `areaResolved` gate in §5.5: flatness only counts as evidence once the window spans
at least five resolvable steps. Both halves of the change are pinned by vectors generated from
this handset's numbers — `fp-quantized-area-device` (0.45 ungated → 0.000) and
`fp-single-area-bucket-device` (0.950 uncapped → 0.600). The `areaCv` cap answers the other side of
the same problem: genuinely coarse hardware and an injected session both report one area bucket,
and one session cannot tell them apart, so `environment` is held at 0.60 — below the strong-signal
threshold by construction — whenever `areaCv` stands alone.

## The same measurement on Android

Everything above is an iPhone number, and the spec constant it produced is an iPhone constant:
`AREA_RESOLVED_STEPS = 4` was calibrated against a `UITouch.majorRadius` grid of ~12.1 pt. Android
reports contact size through `MotionEvent.getTouchMajor()` in pixels, on whatever grid the panel's
driver exposes — almost certainly a finer one. If it is finer, the gate stays open on Android and
`areaFlat` remains live there, which means the two ports agree on the code and disagree on which
branch real hardware takes. That is a legitimate outcome, but it has to be *measured*, not assumed,
and until it is, `areaResolved` is a threshold with one leg.

```bash
tools/measure_android_touches.sh                 # first attached device, all four patterns
tools/measure_android_touches.sh <serial>        # a specific one (adb devices)
PATTERN=press tools/measure_android_touches.sh   # taps | press | scripted | raw
```

The driver builds and installs the sample app and its instrumentation, wakes and unlocks the screen,
runs each pattern in its own instrumentation invocation, and prints the report each one wrote to
logcat under the tag `TGMEASURE`.

| `PATTERN` | Test | What it models |
|---|---|---|
| `taps` | `twelveDefaultTaps` | `element.click` in Appium: `UiDevice.click`, same point |
| `press` | `twelvePressesWithAFixedDuration` | a fixed-duration press / `mobile: longClickGesture` |
| `scripted` | `twelveTapsAtDistinctCoordinatesWithIrregularSleeps` | **the field case**: distinct points, irregular driver-latency sleeps |
| `raw` | `twelveHandBuiltTapsLikeAdbInput` | `adb shell input tap`: a hand-built DOWN and UP with the same event time |

Two things differ from the iOS harness, both of them in Android's favour:

- **UIAutomator is the same injection path Appium uses**, for the same reason XCUITest is on iOS:
  Appium's Android driver *is* UiAutomator2, and `element.click` bottoms out in
  `UiAutomation.injectInputEvent` — which is also what `adb shell input tap` calls. The fourth
  pattern exists because `input tap` reads `uptimeMillis()` once and stamps both events with it, so
  its hold time is zero rather than merely uniform; that is the degenerate end of §6.3 and worth
  seeing on its own.
- **The test runs inside the app's process.** An instrumentation test is not out-of-process the way
  XCUITest is, so the report comes straight off `TouchTrace` and the verdict straight off
  `TouchGuard.debugSnapshot()`, with no label scraping. It also means each pattern can reset the
  trace and rotate the session in-process before it starts.

The Android report carries three lines the iOS one cannot, and they are the ones that decide the
question above:

```
distinct majors  <how many different touchMajor values the session produced>
major quantum    <the smallest non-zero step between them>  → span <n> steps  (5.5 needs >= 4)
inputDevice      <panel name>
  touchMajor ax  min … max … fuzz … resolution …
```

`fuzz` is Android's answer to `majorRadiusTolerance` and `resolution` is the closest thing to a
declared quantum, both read straight off the `InputDevice`. Between the measured step and the
declared one, `areaResolved`'s four-step requirement either has margin on this hardware or does not.

**Not yet run.** No Android handset has been attached since the harness was written, so there is no
Android column in the tables above the way there is an iPhone one. The finger half is the same
procedure as on iOS — the **Measurement** card is at the top of the sample app, with the same
`Reset (finger)` button and the same live report.

## What the harness is made of

| File | Role |
|---|---|
| `tools/measure_ios_touches.sh` | one-command driver: device discovery, signing overrides, report extraction |
| `ios-sdk/ExampleApp/MeasureUITests/MeasureUITests.swift` | the three injection patterns; they measure and print, they do not assert |
| `ios-sdk/ExampleApp/MeasureUITests/ExternalAppMeasureUITests.swift` | the same patterns aimed at an *installed host app* by bundle id, for measuring a real integration |
| `ios-sdk/ExampleApp/ExampleApp/TouchTrace.swift` | the raw-sample recorder and the report |
| `ios-sdk/ExampleApp/ExampleApp/Dashboard.swift` | the **Measurement** section: tap target, reset buttons, live report |
| `tools/measure_android_touches.sh` | the Android driver: device discovery, install, per-pattern runs, logcat extraction |
| `android-sdk/sample-app/src/androidTest/.../MeasureTouchesTest.kt` | the four injection patterns; they measure and print, they do not assert |
| `android-sdk/sample-app/.../TouchTrace.kt` | the raw-sample recorder and the report, Kotlin side |
| `android-sdk/sample-app/.../MainActivity.kt` | the **Measurement** card: tap target, reset buttons, live report |

`TouchTrace` deliberately lives in the example app and not in the SDK. `Log.swift` holds an
invariant that no log line ever contains a coordinate, a force value or a gesture path — the unified
log is readable to anyone with the device attached — and a raw sample dump would break it. So the
recorder is a separate passive `UIGestureRecognizer` in the app, using the same public mechanism the
SDK does: it never assigns its own `state`, so it never recognizes, never consumes a touch, and
cannot change what the app underneath it sees. Nothing it records is transmitted or written to disk.

The Kotlin `TouchTrace` is the same decision with the same reasoning: `Log.kt` keeps coordinates out
of logcat, so the recorder is a `Window.Callback` wrapper in the sample app — the same mechanism the
SDK's own collector uses, reading the event and always returning the delegate's answer, so it can
neither consume a touch nor alter dispatch. It also reads the historical samples Android batches into
each `ACTION_MOVE`, because `MotionEventReader` does; a trace that dropped them would report a
sampling rate the SDK never saw.
