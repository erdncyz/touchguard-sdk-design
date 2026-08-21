# Performance

TouchGuard runs inside someone else's app, on the thread that draws their UI. That constrains the
design more than the detection maths does, so the cost is measured rather than asserted: every
number on this page is printed by a test that runs in the normal suite, and the budget it must stay
inside is an assertion in that same test.

| | Android | iOS |
|---|---|---|
| test | [`PerformanceTest.kt`](../android-sdk/touchguard-core/src/test/kotlin/com/touchguard/core/PerformanceTest.kt) | [`PerformanceTests.swift`](../ios-sdk/Tests/TouchGuardCoreTests/PerformanceTests.swift) |
| run | `./gradlew :touchguard-core:test --tests '*PerformanceTest*'` | `swift test --filter PerformanceTests` |

## The two costs are not the same kind of cost

**The touch path** — `dispatchTouchEvent` on Android, a passive `UIGestureRecognizer` on iOS — runs
on the UI thread for every touch sample, at up to 120 Hz on ProMotion and 240 Hz on some Android
panels. That leaves 4–8 ms between samples and the host application needs essentially all of it.
The budget here is *microseconds per sample*, and equally *bytes per sample*: an allocation-heavy
touch path shows up as GC pauses or stutter during exactly the fast scrolling this SDK exists to
measure. Measuring the scroll must not be the reason the scroll janks.

Accordingly, the touch path does one thing: convert the platform event to a `TouchSample` and
append five doubles to the open gesture's coordinate arrays. No feature is computed, no collection
is built, no string is formatted, nothing is logged.

**The analysis** runs off the UI thread — a coroutine on `Dispatchers.Default`, an `actor` on iOS —
at most once every `analysisMinIntervalMillis` (250 ms by default), over a history capped at
`maxGestureHistory` (100) gestures with pairwise path similarity inside it. That is quadratic in the
history size, which is why the history is capped. Milliseconds are fine here; tens of milliseconds
are fine. Only "slower than the throttle" would be a problem.

## Measured

Apple M4, macOS 26.6.2. Android figures on JBR 21 (JVM, `-server`, JIT-warmed); iOS figures from
`swift test` in both configurations because the difference is large and only one of them is what
ships.

| | Android (JVM) | iOS (`-Onone`, `swift test`) | iOS (`-O`, release) | budget |
|---|---|---|---|---|
| touch path, per sample | **0.036 µs** | 0.160 µs | **0.041 µs** | < 416 ns (Android, 10 % of a 240 Hz interval) · < 830 ns (iOS, 10 % of 120 Hz) |
| touch path, allocation per sample | **139 bytes** | 0 net live blocks | 0 net live blocks | < 256 bytes/sample |
| full analysis, 100 gestures | **p50 0.50 ms · p95 0.89 ms · max 2.75 ms** | p50 4.52 ms | **p50 0.18 ms** | p95 < 50 ms |
| `evaluateAction`, synchronous | **0.35 ms** | 4.45 ms | **0.19 ms** | < 16 ms ≙ one 60 Hz frame |
| history held in RAM, 100 gestures | **104 KiB** | 104 KiB | 104 KiB | < 1 MB |

Read the per-sample cost against the interval it has to fit in: 0.036 µs out of 4.16 ms is
**0.00087 % of the touch budget**. At a sustained 240 Hz that is 8.6 µs of CPU per second.

The two ports agreeing on 104 KiB is not a coincidence and is worth more than either number alone:
it means both hold the same five parallel `Double` arrays per gesture, with the same array lengths,
i.e. the ports are structurally equivalent and not merely numerically equivalent on the vectors.

### Why the assertions are looser than the measurements

Roughly 10× headroom, deliberately. A perf test calibrated to the machine that wrote it fails on a
loaded CI box, and a test that fails for reasons nobody can act on gets muted — at which point it
protects nothing. These budgets are set to catch an order-of-magnitude regression, which is the
failure that actually happens: someone adds a `map { }` to the touch path, or drops the history cap,
and the number moves by 10× rather than 10 %.

### Why the iOS numbers are quoted twice

`swift test` builds `-Onone`. Swift without the optimizer keeps generic specialization, ARC traffic
and bounds checks that release builds remove, so debug is ~4× slower here. The assertions are
written against the *debug* numbers on purpose: a budget that only holds with the optimizer on is a
budget that stops being checked in the configuration developers actually run.

## The allocation numbers mean different things on the two platforms

Android measures churn: `com.sun.management.ThreadMXBean.getThreadAllocatedBytes` gives cumulative
bytes allocated by this thread, which is exactly the right quantity — it counts garbage created,
including garbage collected immediately, because that garbage is what causes the pause.

Darwin exposes no equivalent per-thread counter. `PerformanceTests.swift` therefore measures live
heap *blocks* (`malloc_zone_statistics`) before and after, and asserts that the live set does not
grow in step with the sample count. It cannot see pure churn, so it is the weaker of the two checks
and the doc comment says so. What it does catch is the regression that matters: anything allocating
once per sample makes blocks-in-use climb linearly, while amortized array doubling is logarithmic.

The 139 bytes/sample on Android is not zero and claiming zero would be a lie. It is:

- five `double` appends into growable arrays, with amortized doubling behind them, and
- one `Gesture` object plus five `copyOf` array snapshots per *completed* gesture — which at ~200
  samples per swipe is amortized over 200 samples.

### The measurement immediately paid for itself

The first run of this test reported **244.6 bytes/sample**. The cause was `ArrayList<Double>` in
`GestureBuilder.OpenGesture`: five boxed `java.lang.Double` allocations per sample, ~80 bytes of
immediate garbage per sample, ~80 KB/s of allocation during a scroll. Replacing it with a primitive
`DoubleBuffer` took the figure to 139.4 bytes and the per-sample time from 0.097 µs to 0.036 µs.

That bug was invisible to every other test in the suite — the classifications were identical before
and after. It is the argument for keeping a performance budget as an executable test rather than a
paragraph in a design document. Swift's `[Double]` was already unboxed, so the fix also restored
structural parity between the ports.

## What is bounded, and by what

| Resource | Bound | Set by |
|---|---|---|
| gesture history | `maxGestureHistory` = 100 gestures ≈ 104 KiB | `DetectionConfig` |
| open-gesture buffers | one gesture's samples, released when it completes | — |
| analysis frequency | once per `analysisMinIntervalMillis` = 250 ms | `TouchGuardConfig` |
| persisted data | one UUID (`installationId`) | — |
| threads | none owned; a coroutine dispatcher / one actor | — |

The history bound is a privacy guarantee before it is a memory one (§79): raw coordinates and
pressure live in that ring buffer and nowhere else — never on disk, never transmitted — so its size
is the total raw-data exposure of the SDK at any instant.

## Cost the host cannot avoid

Startup: `initialize()` reads or creates one UUID. On Android that is the first
`EncryptedSharedPreferences` open, which builds a Keystore-backed key — tens of milliseconds on a
cold start, once per install, on a background-safe path. On iOS it is one Keychain query.

Binary size: the Android AAR is code-only — `buildConfig`, `resValues` and `shaders` are all off, so
it adds nothing to the host's resource table and cannot collide with host resource names. The engine
module has no dependency beyond the Kotlin stdlib; `:touchguard` adds `kotlinx-coroutines-android`
and `androidx.security-crypto`, both of which most apps already carry. iOS has no third-party
dependency at all.

Battery: no timer, no polling, no wakelock, no background execution. The SDK does work only while a
finger is on the screen, and analysis is throttled to 4 Hz during that. It stops entirely on
`stop()` and when the app backgrounds.

## Re-measuring

```bash
cd android-sdk && ./gradlew :touchguard-core:test --tests '*PerformanceTest*' --info | grep -E 'touch path|analysis|history'
cd ios-sdk     && swift test --filter PerformanceTests
cd ios-sdk     && swift test -c release --filter PerformanceTests   # the configuration that ships
```

If you change anything on the touch path, run the allocation test before and after. It is the one
number that no functional test will ever catch moving.
