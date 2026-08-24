# TouchGuard Detection Specification

**Spec version:** 1 · **modelVersion:** `1.3.0` · **schemaVersion:** `1`
**Status:** NORMATIVE. This document is the single source of truth for the detection engine.

The Kotlin (`touchguard-core`) and Swift (`TouchGuardCore`) implementations are independent
ports of *this* document. When they disagree, this document wins. Cross-platform parity is
enforced by `shared/test-vectors/` at an absolute tolerance of **±0.001** on every emitted
signal, on `automationScore`, and on `confidence`; `classification` must match exactly.

> **Calibration honesty.** Every constant below is a *documented starting value*, derived from
> published behavioral-biometrics ranges and the reference material in
> [Appendix C](#appendix-c--reference-material), not from our own field data. They are not
> production-calibrated. Nothing here may be hardcoded; see [§9](#9-configuration).

---

## 1. Coordinate spaces and units

Three spaces exist. Mixing them is the most likely source of parity failure, so each is named.

| Space | Definition | Used for |
|---|---|---|
| **device** | raw pixels as reported by the OS | collector input only, never in features |
| **normalized** | `nx = x / screenWidth`, `ny = y / screenHeight`, each ∈ [0,1] | grid binning, telemetry (§35 of the brief) |
| **u-space (diagonal units, `du`)** | `ux = x / diag`, `uy = y / diag` where `diag = sqrt(screenWidth² + screenHeight²)` | **all distance, speed, curvature math** |

u-space exists because *normalized* space is anisotropic: a 1440×3120 screen squashes vertical
motion relative to horizontal, so a normalized-space "distance" is not a distance. u-space is
isotropic and device-independent — the screen diagonal is exactly `1.0 du`. All spatial
thresholds in this document are in `du`; all speeds in `du/s`; all times in **seconds**
(`Double`), except where a threshold is explicitly stated in ms.

If `screenWidth` or `screenHeight` is unavailable or ≤ 0, **all spatial features become
UNAVAILABLE** (see §4). The engine must not substitute a guessed screen size.

## 2. Input model

### 2.1 `TouchSample` (platform-neutral; produced by collectors)

| Field | Type | Notes |
|---|---|---|
| `pointerId` | `Int` | stable within a gesture |
| `phase` | `DOWN \| MOVE \| UP \| CANCEL` | |
| `t` | `Double` | seconds, **monotonic** clock, relative to session start |
| `x`, `y` | `Double` | device pixels |
| `pressure` | `Double?` | `null` when the platform does not report it |
| `size` | `Double?` | normalized contact size, `null` if absent |
| `major`, `minor` | `Double?` | contact ellipse axes, device px, `null` if absent |
| `toolType` | `FINGER \| STYLUS \| MOUSE \| UNKNOWN` | |

Collectors MUST use a monotonic clock (`SystemClock.uptimeMillis` / `event.timestamp`), never
wall-clock time. Wall clock is not monotonic and is attacker-settable (§66 of the brief).

`CANCEL` terminates a gesture and marks it `cancelled = true`; cancelled gestures are recorded
but **excluded from every feature computation**. They are still counted for
`totalGesturesObserved` but not for `gestureCount`.

### 2.2 `Gesture`

Segmentation (normative):

- A gesture **opens** on the first `DOWN` while no pointer is down.
- A gesture **closes** when every pointer has gone `UP` or `CANCEL`.
- The **primary path** is the sample sequence of the pointer whose `pointerId` matched the
  opening `DOWN`. Multi-pointer gestures keep only that path for path features.
- `maxPointerCount > 1` ⇒ type `MULTI_TOUCH`.

Let `D = tEnd − tStart` (s) and `dist = |pLast − pFirst|` in `du`. In order:

| Condition | Type |
|---|---|
| `maxPointerCount > 1` | `MULTI_TOUCH` |
| collector tagged it a scroll | `SCROLL` |
| `dist ≤ 0.02` and `D > 0.50` | `LONG_PRESS` |
| `dist ≤ 0.02` and previous gesture was `TAP`, gap `≤ 0.30`, centroid distance `≤ 0.05` | `DOUBLE_TAP` |
| `dist ≤ 0.02` | `TAP` |
| `D ≤ 0.60` | `SWIPE` |
| otherwise | `DRAG` |

"gap" = `tStart(this) − tEnd(previous)`. The first tap of a double tap stays `TAP`; only the
second is relabelled — the pair is not merged, so timing features still see both.

`TAP`, `SWIPE`, `DRAG` are the V1 priority types (§32 of the brief); the rest are collected,
typed and reported but carry no dedicated features.

### 2.3 History buffer

A bounded ring buffer of the most recent `maxGestureHistory` (default 100) gestures, in
memory only. Raw samples are retained **only** inside this buffer and are never written to
disk and never transmitted (§78, §80 of the brief). Eviction is strictly oldest-first.

## 3. Deterministic primitives

Parity depends on these being identical, so they are specified rather than assumed.

- All arithmetic in IEEE-754 `double` (Kotlin `Double`, Swift `Double`).
- **Summation order is index order, ascending.** No pairwise/Kahan compensation, no
  parallel reduction, no `reduce` with an unspecified order.
- `mean(v)` = `sum(v) / n`.
- `sd(v)` = **sample** standard deviation, `sqrt( Σ(vᵢ − mean)² / (n − 1) )`, requires `n ≥ 2`;
  the squared-deviation sum is also accumulated in ascending index order. Returns UNAVAILABLE
  for `n < 2`.
- `cv(v)` = `sd(v) / |mean(v)|`; UNAVAILABLE when `n < 2` or `mean(v) == 0`.
- `clamp01(x)` = `min(1, max(0, x))`; `clamp01(NaN)` is **defined as `0`** and must be
  implemented explicitly, because `min`/`max` propagate NaN differently across platforms.
- `log2(x)` MUST be computed as `ln(x) / ln(2.0)`. Platform `log2` intrinsics differ in the
  last bits; this makes both ports use the same code path.
- Entropy over a binned distribution with counts `cᵢ`, total `n`, `B` bins:
  `H = −Σ_{cᵢ>0} pᵢ·log2(pᵢ)` with `pᵢ = cᵢ/n`, iterating bins in ascending index order.
  **Normalized** entropy `Hₙ = H / log2(min(n, B))`, and `Hₙ = 0` when `min(n,B) ≤ 1`.
  Dividing by `log2(min(n,B))` rather than `log2(B)` is deliberate: with 8 samples you cannot
  occupy more than 8 bins, so normalizing by `log2(B)` would report artificially low entropy
  for small samples and manufacture automation risk.
- `median(v)`: sort ascending; odd `n` → middle element; even `n` → mean of the two middle
  elements. Sort must be deterministic for equal keys (use a stable sort or sort of primitives).
- Angles via `atan2(dy, dx)`. Angle difference is wrapped to `(−π, π]` by
  `wrap(a) = a − 2π·round(a / 2π)`, with `round` = round-half-away-from-zero.

### 3.1 Path resampling (`resample32`)

Used by the repetition signal. Input: primary-path points in `du`. Output: exactly 32 points.

1. Compute cumulative arc length `s₀ = 0 … s_{n−1} = L`.
2. If `n < 2` or `L == 0` → return 32 copies of the first point.
3. For `k = 0 … 31`: `target = L · k / 31`; find the **smallest** `i` with `s_{i+1} ≥ target`;
   `f = (target − sᵢ) / (s_{i+1} − sᵢ)` (with `f = 0` if that denominator is 0);
   emit `pᵢ + f·(p_{i+1} − pᵢ)`.
4. Point 0 is exactly the first input point and point 31 exactly the last.

### 3.2 Shape normalization (`shapeNormalize`)

Applied to a `resample32` output to compare *shape* independently of position and scale:
subtract the centroid, then divide by `rms = sqrt( Σ|pᵢ − centroid|² / 32 )`. If `rms == 0`,
return 32 zero points.

## 4. Feature availability

Every signal and sub-feature carries a tri-state (§31 of the brief):

```
AVAILABLE     enough valid input existed to compute it
UNAVAILABLE   the platform or this session cannot supply the input
UNKNOWN       input may exist but not enough of it yet
```

**Absence never raises risk.** This is a hard invariant, enforced structurally: an
`UNAVAILABLE`/`UNKNOWN` term is *removed from the weighted mean and its weight is
renormalized away*, rather than being defaulted to any value. A device that reports no
pressure must score identically to one whose pressure happens to be uninformative.

## 5. Signals

Five signals, each producing a risk in `[0,1]` where 1 = maximally automation-like.

| Signal | Weight | Minimum input | Rationale for the weight |
|---|---|---|---|
| `timing` | 0.28 | ≥ 4 gestures | hardest for naive automation to fake, cheap to compute |
| `repetition` | 0.28 | ≥ 4 same-type gestures | the record/replay killer |
| `trajectory` | 0.22 | ≥ 3 path gestures, median ≥ 6 samples | strong but needs path sampling density |
| `coordinate` | 0.12 | ≥ 6 gestures | weak alone, easily coincidental for humans |
| `environment` | 0.10 | capability-demonstrated (§5.5) | precise but narrowly applicable |

Weights sum to `1.00`. They are configuration, not constants.

### 5.1 `timing` — weight 0.28

Inputs, taken over the history in chronological order, excluding cancelled gestures:

- **inter-gesture intervals** `Iⱼ = tStart_{j+1} − tEnd_j` seconds, `j = 0 … m−2`. Requires
  `m ≥ 4` gestures (≥ 3 intervals). Intervals `> 60 s` are dropped as idle gaps, not behavior.
- **tap durations** `Dₖ`: durations of `TAP` and `DOUBLE_TAP` gestures. Requires ≥ 3.

| Sub-feature | Weight | Formula |
|---|---|---|
| `intervalCv` | 0.20 | `clamp01(1 − cv(I) / 0.35)` |
| `durationCv` | 0.35 | `clamp01(1 − cv(D) / 0.25)` |
| `intervalQuantization` | 0.30 | see below |
| `intervalEntropy` | 0.15 | `clamp01(1 − Hₙ(I) / 0.60)`, 16 log-spaced bins over [10 ms, 10 s] |

The weights are ordered by **how hard the quantity is to forge**, not by how obvious it looks.
Randomising sleep durations is one line of script, so `intervalCv` — the most intuitive
timing tell — is the *least* trustworthy and carries the lowest weight. Varying the
finger-down duration of an injected tap requires control the automation frameworks in the
threat model do not expose, so `durationCv` carries the most. `intervalQuantization` sits
between: it survives randomisation but not a change of API.

`intervalQuantization` catches the *jittered* script that `intervalCv` misses — e.g.
`sleep(randomChoice(100, 200, 300))` has a healthy CV but every interval lands on a 100 ms
grid. For each candidate grid `g ∈ {5, 10, 16, 20, 25, 32, 50, 100}` ms, with intervals
converted to ms and **rounded to the nearest integer ms**:

```
rᵢ  = min(Iᵢ mod g, g − (Iᵢ mod g)) / g        ∈ [0, 0.5]
q_g = 1 − 2·mean(r)
q   = max over g of q_g
risk = clamp01( (q − 0.5) / 0.5 )
```

Uniformly random intervals give `mean(r) ≈ 0.25`, so `q ≈ 0.5` and risk ≈ 0; perfectly
gridded intervals give `q = 1` and risk 1. The 16 ms and 32 ms candidates exist because
frame-locked automation aligns to 60 Hz vsync.

Log-spaced bin edges for `intervalEntropy` are `10 ms · (1000)^(i/16)`, `i = 0…16`; values
below the first edge fall in bin 0, above the last in bin 15.

`timing = ` weighted mean of AVAILABLE sub-features, weights renormalized.

**Human anchor:** inter-tap-interval CV for real users typically 0.3–0.8; scripts ≈ 0.

### 5.2 `repetition` — weight 0.28

The record/replay and auto-clicker signal (§39 of the brief). Take the last
`M = min(historySize, 20)` non-cancelled gestures. Form all unordered pairs **of the same
gesture type**. Requires ≥ 6 such pairs (≈ 4 same-type gestures), else UNKNOWN.

For each pair, similarity terms in `[0,1]`:

| Term | Weight | Formula | Applies to |
|---|---|---|---|
| `shape` | 0.40 | `clamp01(1 − meanPointDistance(shapeNormalize(resample32(a)), …(b)) / 0.35)` | path gestures only |
| `position` | 0.25 | `clamp01(1 − dPos / 0.05)` | all |
| `duration` | 0.20 | `clamp01(1 − relDiff(Dₐ, D_b) / 0.30)` | all |
| `velocity` | 0.15 | `clamp01(1 − relDiff(vₐ, v_b) / 0.30)` | path gestures only |

where `relDiff(p, q) = |p − q| / max(1e−9, 0.5·(p + q))`, `v` = mean speed = `pathLength / D`
in `du/s`, and `dPos` = for non-path gestures the distance between the two gestures' **first
sample positions**; for path gestures the mean of the first-sample distance and the
last-sample distance. Terms that do not apply are dropped and
weights renormalized (so a tap pair is judged on position + duration only).

`sᵢⱼ` = weighted mean of the pair's terms. A pair is a **duplicate** when `sᵢⱼ ≥ 0.90` **and
both gestures are path gestures**. Then:

```
dupGestureFraction = |{ gestures with ≥ 1 duplicate partner }| / |gestures in window|
repetition         = max( clamp01( (mean(s) − 0.55) / 0.35 ),
                          clamp01( dupGestureFraction / 0.30 ) )
```

Two details here were both arrived at by measuring the formula against adversarial cases, and
both matter more than they look:

**Duplicated *gestures*, not duplicated *pairs*.** A replay tool cycling a library of 5
recordings across 20 gestures produces only ≈ 16 % duplicate *pairs* — and that figure keeps
falling as the library grows, so a pair-fraction threshold is defeated by simply recording
more gestures. The same session has 100 % duplicated *gestures*. Counting gestures makes the
measure invariant to replay-library size.

**Duplicates are only claimed for path pairs.** A tap pair offers just two comparable
dimensions (position, duration). Across the hundreds of pairs a long session produces, some
pairs of *genuine human* taps coincidentally match on both — measured at enough of them to
flag a real user who pressed one button 32 times. A path pair must additionally agree on
shape (weight 0.40) and velocity. Four agreeing dimensions is evidence; two is chance. Tap
sessions are therefore judged by `mean(s)` alone, which still saturates for a real
auto-clicker because its durations are identical rather than merely similar.

The `max` of a central-tendency term and a duplicate term is deliberate: a replay attack that
fires 5 identical gestures among 20 varied ones barely moves `mean(s)`, but saturates
`dupGestureFraction`.

**Worked false-positive check — a human tapping the same button 30 times.** `position ≈ 1.0`
(same button), but human tap-duration CV ≈ 0.25 means the mean relative duration difference is
≈ 0.28, so `duration ≈ clamp01(1 − 0.28/0.30) ≈ 0.07`; no shape or velocity terms apply.
`mean(s) ≈ (0.25·1.0 + 0.20·0.07) / 0.45 ≈ 0.59` → first term ≈ 0.11, `dupFraction ≈ 0` →
**`repetition ≈ 0.11`**. The signal correctly declines to fire. An auto-clicker on that same
button has `duration ≈ 1.0` → `mean(s) ≈ 1.0` → `repetition = 1.0`.

### 5.3 `trajectory` — weight 0.22

Path gestures (`SWIPE`, `DRAG`, `SCROLL`) only. A gesture participates if its primary path has
≥ 6 samples. Requires ≥ 3 participating gestures, **and** the median primary-path sample count
across them must be ≥ 6 — otherwise the whole signal is UNAVAILABLE.

That median guard is a false-positive defence, not a nicety: Android coalesces `MOVE` events
under load and some devices deliver 2–3 points for a real human swipe. Straightness and
velocity-variance computed on 3 points look exactly like a scripted linear drag. When the
sampling is too sparse to tell the difference, the honest answer is "no signal".

Per participating gesture, with `L` = path length, `S` = straight-line start→end distance,
speeds `vᵢ = |Δp| / Δt` over consecutive samples with `Δt > 0`, and accelerations
`aᵢ = (v_{i+1} − vᵢ) / (t_{i+2} − t_{i+1})`:

| Sub-feature | Weight | Minimum samples | Formula |
|---|---|---|---|
| `pathEfficiency` | 0.30 | `L > 0` | `clamp01( (S/L − 0.97) / 0.03 )` |
| `velocityCv` | 0.30 | ≥ 3 speeds | `clamp01(1 − cv(v) / 0.35)` |
| `pathDeviation` | 0.20 | ≥ 6, `S > 0` | `clamp01(1 − (meanPerpDeviation / S) / 0.025)` |
| `microCorrection` | 0.10 | **≥ 12** | `1.0` if no turn with `\|Δθ\| > 0.35 rad` exists, else `clamp01(1 − count/3)` |
| `jerk` | 0.10 | ≥ 8 samples and ≥ 2 accelerations | `clamp01(1 − cv(a) / 0.60)` |

`meanPerpDeviation` is the mean perpendicular distance from the chord (first point → last
point) over the 32 points of `resample32(path)`.

`pathDeviation` replaces the more obvious "mean direction change per unit length": that
quantity is **sampling-rate dependent** in a way that inverts the signal. Direction-change
magnitude per segment shrinks as sampling gets finer, so a human swipe delivered as 6
coalesced points and a scripted linear drag produce indistinguishable — and low — values,
which the formula would then read as *automation*. Perpendicular deviation from the chord is
invariant under both resampling and linear interpolation, so it measures the same physical
bow of the path regardless of how densely the OS sampled it.

`microCorrection` requires **≥ 12 samples** for the same reason: "no direction reversals were
observed" is only evidence of machine-like motion if the sampling was dense enough to have
observed one. Below that threshold the term is UNAVAILABLE and its weight renormalizes away,
per §4 — it must not default to `1.0`.

`trajectory` = **median** of the per-gesture weighted means. The median, not the mean, so that
one genuinely straight human flick among ten curved ones cannot drag the signal up.

**Human anchors:** real swipe paths run ≈ 4.8 % longer than the straight line
(`S/L ≈ 0.954`), well under the 0.97 floor; human within-swipe speed CV ≈ 0.51 vs ≈ 0 for
injected linear interpolation. The `pathDeviation` reference of 0.025 follows from the same
4.8 % redundancy figure: for a smoothly bowed path, `L/S ≈ 1 + (8/3)(h/S)²`, so 4.8 %
redundancy implies a sagitta `h ≈ 0.13·S` and a mean perpendicular deviation of `≈ (2/3)h ≈
0.09·S`. The 0.025 reference therefore sits roughly 3.5× below the human central value,
leaving margin for swipes that are genuinely straighter than average.

### 5.4 `coordinate` — weight 0.12

Requires ≥ 6 non-cancelled gestures.

| Sub-feature | Weight | Formula |
|---|---|---|
| `exactRepeat` | 0.55 | `clamp01(exactRepeatRate / 0.50)` |
| `spatialEntropy` | 0.45 | `clamp01(1 − Hₙ(startPoints) / 0.70)` over a 16×32 normalized grid (512 bins) |

`exactRepeatRate` = fraction of gesture start points lying within **0.0005 du** of any earlier
start point. On a 1440×3120 screen that tolerance is ≈ 1.7 px — it detects *bit-identical*
injected coordinates, not "the user pressed the same button". Human finger placement on a
repeated target varies by far more than 2 px, which is exactly why the tolerance is this tight
and the weight is this low. Grid bins are `floor(nx·16)` and `floor(ny·32)`, clamped to
`[0,15]` and `[0,31]`, index = `by·16 + bx`.

### 5.5 `environment` — weight 0.10, gated by capability demonstration

Injected input (`adb shell input`, UIAutomator, XCUITest) commonly arrives with
`pressure == 1.0` exactly and zero contact area, while real fingers produce continuous
variation. The naive check is also a notorious false-positive generator, because **many real
devices report a constant `pressure` of exactly 1.0 and a `size` of 0 for every genuine
touch** — they simply have no pressure or area sensing. "Constant pressure" alone cannot
distinguish *injected event* from *device without a pressure sensor*, and §31 forbids
penalising the latter.

So this signal is gated on the device proving, within the current session, that it *can*
measure the thing:

```
pressureCapable = at some point this session, sd(pressure over one gesture's samples) > 0
areaCapable     = at some point this session, some sample had major > 0 or size > 0
```

Only a capability that has been demonstrated contributes; otherwise that term is UNAVAILABLE.
Evaluated over the last `min(historySize, 20)` gestures. Let `A` be every present `major` value
in that window:

```
areaQuantum  = smallest strictly positive difference between two distinct values of A
               (undefined when A holds fewer than 2 distinct values)
areaResolved = areaQuantum is defined and (max(A) − min(A)) / areaQuantum ≥ 4
```

| Sub-feature | Weight | Precondition | Formula |
|---|---|---|---|
| `pressureFlat` | 0.50 | `pressureCapable` | fraction of gestures with ≥ 3 samples whose pressure `sd == 0` exactly, `clamp01(fraction / 0.5)` |
| `pressureCv` | 0.30 | `pressureCapable` | `clamp01(1 − cv(all pressures) / 0.23)` |
| `areaFlat` | 0.20 | `areaCapable` **and** `areaResolved` | fraction of gestures with ≥ 3 `major` samples whose `major` `sd == 0` exactly, `clamp01(fraction / 0.5)` |
| `areaCv` | 0.20 | `areaCapable` and `\|A\| ≥ 2` | `clamp01(1 − cv(A) / 0.12)` |

If neither capability is demonstrated, `environment` is UNAVAILABLE and its 0.10 renormalizes
away — a device with no pressure hardware is scored purely on timing, repetition, trajectory
and coordinates, exactly as intended.

**`areaResolved` is normative and load-bearing.** `areaFlat` asks whether the contact patch was
*exactly* constant within a gesture, and that question is only meaningful if the platform could
have reported it changing. Measured on an iPhone 15 Pro Max, `UITouch.majorRadius` for a real
finger is quantized to multiples of ≈ 12.1 pt — the whole session produced two distinct values,
12.104 and 24.208, with `majorRadiusTolerance` 6.052, exactly half a step. A genuine swipe
therefore sits on one step for its whole duration and `sd == 0` **exactly**, so unguarded
`areaFlat` reached 1.0 for a real hand and put the full 0.10 of `environment` behind an
accusation of the user. §31 forbids penalising a device for the coarseness of its sensor, so the
term now requires the window to contain at least five resolvable steps before flatness counts as
evidence at all.

**`areaCv` is capped when it stands alone.** Constant contact area across gestures separates
injected input cleanly — the same measurement gives cv 0.354 for a finger and 0.0000 for
XCUITest-injected taps, which all report one identical radius — but "one area bucket for every
touch" is also how genuinely coarse hardware behaves, and this SDK cannot tell those apart from
one session. So when `areaCv` is the *only* available sub-feature, `environment` is capped:

```
environment = min(weightedMean(terms), 0.60)     when areaCv is the only AVAILABLE sub-feature
```

0.60 is below the 0.70 strong-signal threshold of §6.1 by construction. Constant area can raise
the graded score and it can corroborate, but it can never cast one of the two strong-signal
votes needed to accuse, and therefore can never on its own turn a coarse-sensor device into an
AUTOMATION verdict.

`isEmulator` / `isSimulator` and the raw capability booleans are reported as **context flags
only** and contribute nothing to the score. An emulator is a development environment, not a
bot (§50 of the brief).

**Human anchor:** human pressure CV ≈ 0.23; scripts and HID injection ≈ 0. Human contact-area CV
is **0.354 measured on hardware** against exactly 0.0 for injected taps, so the 0.12 reference
leaves a 2.9× margin against a real hand.

The synthetic human vectors are *tighter* than the real hand — they draw `major` from a 9–15 pt
range, giving CV 0.118–0.158, and the narrowest of them (`boundary-three-gestures`, three taps)
therefore brushes the reference and scores a non-zero `areaCv`. That is stated rather than tuned
away: the resulting contribution to `automationScore` is 0.003, and the generator's range, not
the reference, is what is unrealistic. The reference is anchored to the hardware measurement.

## 6. Fusion → `automationScore`

```
availableWeight = Σ wᵢ  over AVAILABLE signals          (signal order: timing, repetition,
rawScore        = Σ (wᵢ · rᵢ) / availableWeight          trajectory, coordinate, environment)
```

If `availableWeight == 0` → `insufficientData`, `automationScore = 0`, `confidence = 0`,
classification `UNKNOWN`.

### 6.1 Corroboration gate — the primary false-positive defence

§43 of the brief ("never decide on one signal") is enforced structurally rather than left to
threshold tuning:

```
strongCount = |{ i : signal i is AVAILABLE and rᵢ ≥ 0.70 }|

automationScore = strongCount ≥ 2
                ? rawScore
                : min(rawScore, automationThreshold − 0.001)
```

The consequence is absolute: **no single signal, at any magnitude, can ever produce
`AUTOMATION`.** A user who happens to tap one pixel repeatedly, or whose swipes happen to be
dead straight, cannot be flagged. Two independent behavioral dimensions must both be extreme.

The gate references the *configured* `automationThreshold`, so it remains coherent if an
integrator retunes thresholds.

### 6.2 Decisive evidence override — replay

A weighted mean is structurally unable to express *"one dimension is conclusive"*, and there
is exactly one case in V1 where a single dimension genuinely is.

A record/replay tool reproduces **human** trajectories, because it recorded a human. Its
`trajectory` signal therefore correctly reads as innocent (≈ 0.13), and its inter-gesture
timing is trivially randomised (≈ 0.30). Averaging those honest low readings against a
saturated `repetition` yields ≈ 0.47 — comfortably `UNKNOWN` — even though 20 gestures whose
shape, position, duration *and* velocity all match to within tight tolerances is something a
human hand cannot physically produce. Averaging is the wrong operator for conclusive evidence.

So, applied **after** the §6.1 gate:

```
decisiveReplay = repetition is AVAILABLE
                 and repetition        ≥ 0.95
                 and dupGestureFraction ≥ 0.60
                 and pairCount          ≥ 12
                 and gestureCount       ≥ 8

if decisiveReplay:  automationScore = max(automationScore, 0.90)
```

Then `automationScore` is clamped to `[0,1]`.

This override bypasses the corroboration gate, so it is guarded far more tightly than the
gate is. The empirical justification: the hardest *human* adversary for this rule is repeated
same-direction feed scrolling — the most common gesture behavior that exists, and the most
superficially replay-like. Measured against `fp-repeated-scrolling`, human scrolling reaches
`dupGestureFraction = 0.10`. The threshold is 0.60, roughly **6× above** the worst human case,
and requires `repetition ≥ 0.95` on top. It also cannot trigger from tap sessions at all,
since §5.2 only claims duplicates for path pairs.

New overrides must clear the same bar: a measured margin against the hardest human behavior
that resembles them, recorded in Appendix B as a permanent regression vector. §6.3 is the
second and last one in V1.

### 6.3 Decisive evidence override — machine-uniform tap hold

Tap-only injected input defeats every graded signal at once, and not by accident:

- `repetition` **cannot** exceed 0.0 for taps on different targets. §5.2 gives tap pairs only
  the position (0.25) and duration (0.20) terms, so even two taps identical in both reach
  `mean(s) = 0.20/0.45 ≈ 0.444`, below the 0.55 offset. Its 0.28 of weight votes "human" on
  evidence it structurally cannot assess.
- `trajectory` is UNKNOWN — there are no path gestures.
- `environment` is nearly mute on a device without force sensing: `pressureCapable` is false,
  and `areaFlat` needs three `major` samples inside one gesture, which a two-sample tap never
  has. Only `areaCv` survives, and standing alone it is capped at 0.60 (§5.5) — worth
  `0.10 × 0.60 / availableWeight` and no strong-signal vote. If the platform reports no contact
  radius at all, the signal is UNAVAILABLE outright and even that is gone.
- `intervalCv`, `intervalQuantization` and `intervalEntropy` all read innocent, because a
  driver's round-trip latency is genuinely irregular. The script pays nothing for this.

What survives is the finger-down duration, which the automation frameworks in the threat model
do not expose — the same reasoning that already gives `durationCv` the heaviest weight in
§5.1. But weight is not enough: with `trajectory` gone and `environment` capped, a saturated
`durationCv` reaches just `0.28 × 0.35 / 0.78 = 0.126` of the final score. Measured on
`bot-appium-taps`, the graded score is 0.258 — `HUMAN`, and it gets *better* for the attacker as
the run grows longer.

So, applied **after** §6.1 and independently of §6.2:

```
decisiveFixedHold = timing is AVAILABLE
                    and durationCv is computed          (i.e. ≥ 3 tap durations, §5.1)
                    and durationCount ≥ 8               (decisiveMinTapDurations)
                    and durationCv    ≤ 0.02            (decisiveDurationCvMax)
                    and NOT accessibilityActive

if decisiveFixedHold:  automationScore = max(automationScore, 0.90)
```

`durationCount` is the number of tap durations `cv(D)` was measured over, published into the
`timing` detail bag for this purpose.

**The accessibility exclusion is normative and load-bearing.** An assistive service holds every
tap for an identical time: `fp-accessibility-user` measures `durationCv = 0.0000`. The
override's premise is that no *hand* holds this uniformly, and an assistive service is a
legitimate non-hand input source for which that premise is measurably false. §7.1's rule that
damping lands on confidence rather than the score governs the *weighted mean*; an override is
by construction not the weighted mean, and relying on the confidence gate alone would still
hand the host app an `automationScore` of 0.90 for a VoiceOver user. A host that reads the
score rather than the label — which §52 explicitly invites — would then act on a false
accusation whatever the classification says.

**Empirical justification.** Three independent measurements, all reproducible with
`shared/tools/probe.py`:

| Hardest legitimate case | Lowest `durationCv` | Margin over 0.02 |
|---|---|---|
| Calibrated guard suite (`fp-no-pressure-device` is the floor) | 0.216 | 10.8× |
| 599 synthetic human tap sessions at `n = 8` | 0.112 | 5.6× |
| The same, with event timestamps quantized to a 60 Hz refresh boundary | 0.086 | 4.3× |

The third row is why the threshold is not looser: display-refresh quantization is the only
plausible mechanism by which a real hand could produce near-identical durations, and 0.02 stays
clear of it. `durationCount ≥ 8` is why the threshold is not tighter — the human floor rises
with the sample count (0.035 at 4 taps, 0.078 at 7, 0.112 at 8), and eight is where it clears
0.02 by the ~6× margin §6.2 set as the precedent. At four taps the margin would be 1.75×.

**Known limitation.** ±4 ms of jitter on the hold time takes `durationCv` to 0.024 and defeats
this override; the graded score then returns to ≈ 0.205. This is the same class of limitation
as §5.1's `intervalCv`: the tell is worthless against an attacker who knows to vary the
quantity. It costs a W3C Actions `pause` per tap, which XCUITest's own `tap()` does not offer.
Recorded here rather than tuned away, because the alternative — a looser threshold — spends
false-positive margin the guard suite is not willing to give up.

## 7. `confidence`

`confidence` answers "how much should this score be trusted", and is computed **independently
of the score's value** — a high score with thin evidence must yield `UNKNOWN`, not
`AUTOMATION` (§45 of the brief).

| Component | Weight | Formula |
|---|---|---|
| `sampleSufficiency` | 0.40 | `clamp01(gestureCount / 8)` |
| `signalCoverage` | 0.25 | `availableWeight` (weights sum to 1, so this is already a fraction) |
| `signalAgreement` | 0.20 | `1 − 0.5·clamp01( sd(available rᵢ) / 0.50 )`, i.e. bounded to `[0.5, 1.0]`; **0.5** when only one signal is available |
| `gestureDiversity` | 0.15 | `clamp01(distinctGestureTypes / 2)` |

```
confidence = exp( Σ wₖ · ln(max(cₖ, 0.01)) )
```

A **weighted geometric** mean, so that any single collapsed component drags the result down —
an arithmetic mean would let 30 gestures of a single type with one available signal masquerade
as confident.

`signalAgreement` is deliberately **bounded below at 0.5** rather than allowed to reach 0.
Disagreement between signals is a mild caution, not a veto. An unbounded dispersion penalty
double-counts the corroboration requirement already enforced structurally in §6.1, and in
combination with the geometric mean it made *any* session with one dissenting signal
permanently unclassifiable — including sessions where the dissent was simply an honest signal
correctly reporting low risk on its own dimension.

`sampleSufficiency` reaches 1.0 at **8** gestures while `minimumGestures` defaults to 3. The
gap is intentional, and so is how small both numbers are: a verdict that arrives after 30
gestures arrives after the thing it was supposed to protect has already happened. What actually
decides when the engine may speak is not `minimumGestures` — it is the arithmetic of §5's
minimum inputs. At 3 gestures only `environment` can be available, so `signalCoverage` is 0.10
and confidence cannot exceed ≈0.30; the report is `UNKNOWN` / `LOW_CONFIDENCE` no matter what
the score says. The **4th** gesture is the first at which behavioral evidence exists at all
(`timing` needs ≥ 4 gestures, `repetition` needs ≥ 6 same-type pairs = 4 same-type gestures),
lifting coverage to 0.66 and confidence over the 0.50 floor. So in practice: nothing before
gesture 4, a verdict from gesture 4 onward when the evidence agrees, and `UNKNOWN` whenever it
does not.

`minimumGestures = 3` is therefore a floor on *arithmetic*, not on trust — the confidence gate
is what withholds early verdicts, and it does so on the actual evidence present rather than on
a gesture count that says nothing about quality. Integrators who want the older, more
conservative behavior raise `minimumConfidence` and `confidenceFullSampleCount` back up rather
than raising `minimumGestures`; published gesture-fingerprinting practice asks for ≥ 30 swipes
before a *formal* identity claim, which is a stricter question than "is a human holding this
phone".

### 7.1 Accessibility handling

Assistive services (TalkBack, Switch Access, VoiceOver, Switch Control, AssistiveTouch)
synthesize touches on a real user's behalf, so their output *legitimately* looks scripted:
uniform durations, identical coordinates, linear paths. Treating that as automation would
misclassify disabled users — the worst false positive this system can produce.

When `accessibilityActive`:

```
effectiveMinimumGestures = minimumGestures × 3            (ACCESSIBILITY_SAMPLE_MULTIPLIER)
confidence               = confidence × 0.5               (ACCESSIBILITY_CONFIDENCE_FACTOR)
```

The damping factor is **defined relative to `minimumConfidence`**, not chosen independently:
`accessibilityConfidenceFactor × 1.0 ≤ minimumConfidence` must hold, so that no assistive
session can be classified even at perfect confidence. That is why lowering the confidence floor
to 0.50 lowered the factor to 0.50 with it. Anyone recalibrating one must recalibrate the
other; leaving the factor above the floor is how a fixed-interval scripted stream starts being
reported as `AUTOMATION` on a device with VoiceOver on, which is the single worst outcome this
engine can produce. With the §9 defaults the assistive floor is 9 gestures and the damped
confidence tops out at 0.50 − ε.

Damping lands on **confidence, not on the score**. Suppressing the score would silently
relabel these sessions `HUMAN` — a claim the engine has not earned. Reducing confidence moves
them to `UNKNOWN`, which is the truthful statement: *this input stream is not behaviorally
interpretable by this engine.* Accessibility state is reported as a context flag so an
integrator can apply its own policy.

## 8. Classification

```
if gestureCount < effectiveMinimumGestures  → UNKNOWN   (reason: INSUFFICIENT_DATA)
if availableWeight == 0                     → UNKNOWN   (reason: NO_SIGNALS)
if confidence < minimumConfidence           → UNKNOWN   (reason: LOW_CONFIDENCE)
if automationScore ≥ automationThreshold    → AUTOMATION
if automationScore ≤ humanThreshold         → HUMAN
otherwise                                   → UNKNOWN   (reason: INDETERMINATE)
```

Evaluated strictly in this order. The `reason` is exposed on the debug snapshot only; the
public API surface stays the three-valued enum (§110 of the brief).

Note the asymmetry: `AUTOMATION` requires a score at or above `automationThreshold` **and**
two corroborating strong signals **and** sufficient confidence **and** sufficient samples.
`HUMAN` requires only a low score with confidence. The system is built to fail toward
`UNKNOWN` and `HUMAN`, never toward `AUTOMATION`.

## 9. Configuration

Nothing above may be hardcoded (§47 of the brief). Defaults:

```
minimumGestures                  = 3
humanThreshold                   = 0.30
automationThreshold              = 0.75
minimumConfidence                = 0.50
maxGestureHistory                = 100
sessionTimeoutMinutes            = 30
corroborationSignalMin           = 0.70
corroborationRequiredSignals     = 2
decisiveRepetitionMin            = 0.95
decisiveDupGestureMin            = 0.60
decisiveMinPairs                 = 12
decisiveMinGestures              = 8
decisiveDurationCvMax            = 0.02
decisiveMinTapDurations          = 8
decisiveScoreFloor               = 0.90
confidenceFullSampleCount        = 8
accessibilitySampleMultiplier    = 3
accessibilityConfidenceFactor    = 0.50
signalWeights = { timing: 0.28, repetition: 0.28, trajectory: 0.22,
                  coordinate: 0.12, environment: 0.10 }
```

Invalid configuration (negative values, `humanThreshold > automationThreshold`, weights not
summing to a positive number) must be rejected at `initialize()` by falling back to defaults
and reporting through the debug channel — never by throwing into the host app (§85).

## 10. Android ↔ iOS touch feature compatibility matrix

| Feature | Android source | iOS source | Parity |
|---|---|---|---|
| position | `MotionEvent.getX/getY`, `rawX/rawY` | `UITouch.location(in:)` | full |
| timestamp | `eventTime`, `downTime` (ms, uptime) | `UITouch.timestamp` (s, boot) | full after conversion to seconds |
| historical samples | `getHistoricalX/Y/EventTime` — **must be drained** | `UIEvent.coalescedTouches(for:)` | full if both are drained |
| pressure | `getPressure()` — 0…1, often constant 1.0 | `force` / `maximumPossibleForce` | partial — see below |
| contact area | `getSize()`, `touchMajor/Minor`, `toolMajor/Minor` | `majorRadius`, `majorRadiusTolerance` | partial, different units |
| orientation | `getOrientation()` | *(none)* | Android only, unused in V1 |
| pointer count | `getPointerCount()` | `event.allTouches` count | full |
| tool type | `getToolType()` | `UITouch.type` (`.direct/.pencil/.indirect…`) | approximate mapping |
| tap count | derived by us | `UITouch.tapCount` | we derive on both, for parity |
| accessibility state | `AccessibilityManager.isTouchExplorationEnabled` + enabled-services scan | `UIAccessibility.isVoiceOverRunning` / `isSwitchControlRunning` / `isAssistiveTouchRunning` | approximate |
| scroll flag | `MotionEvent` from `InputDevice.SOURCE_CLASS_POINTER` axis | `UIScrollView` delegate (not wired in V1) | Android only |

**Pressure caveat.** Android reports a device-dependent 0…1 value that is a constant `1.0` on
many models; iOS reports `force` only on 3D-Touch-capable hardware and otherwise a value
tracking `maximumPossibleForce`. Neither is comparable across platforms in absolute terms.
This is why §5.5 uses pressure only through *variability* (CV, flatness) and only after the
device demonstrates it can vary — never through absolute magnitude.

We deliberately do **not** use `MotionEvent.FLAG_WINDOW_IS_OBSCURED`, injected-event flags, or
any "is this synthetic" OS hint, per §26 of the brief. No such reliable flag exists, and the
ones that resemble it are trivially bypassed by the automation frameworks in the threat model.

Accelerometer and gyroscope features (which the reference material in Appendix C shows to be
informative — a genuinely hand-held phone is never perfectly still) are **out of V1 scope**:
they add a sensor dependency, need hand-held/flat/walking context to interpret, and were not
in the requested data inventory. Recorded here as the highest-value V2 candidate.

## 11. Android ↔ iOS device info compatibility matrix

| Field | Android | iOS | Notes |
|---|---|---|---|
| `platform` | `"android"` | `"ios"` | |
| `manufacturer` | `Build.MANUFACTURER` | `"Apple"` | constant on iOS |
| `model` | `Build.MODEL` (`SM-S938B`) | `utsname.machine` (`iPhone17,3`) | Android is marketing-ish, iOS is an internal id; both are model classes, not device identities |
| `osVersion` | `Build.VERSION.RELEASE` | `UIDevice.systemVersion` | |
| `appVersion` / `appBuild` | `PackageInfo.versionName` / `longVersionCode` | `CFBundleShortVersionString` / `CFBundleVersion` | |
| `sdkVersion` | SDK constant | SDK constant | |
| `screenWidth/Height` | `WindowMetrics.bounds` (API 30+) else `DisplayMetrics` | `UIScreen.nativeBounds` | **pixels on both** |
| `screenScale` | `density` | `UIScreen.nativeScale` | |
| `screenDensity` | `densityDpi` | derived `scale × 163` | approximate on iOS |
| `refreshRate` | `Display.refreshRate` | `UIScreen.maximumFramesPerSecond` | iOS reports max, not current |
| `locale` | `Locale.getDefault().toLanguageTag()` | `Locale.current.identifier` normalized to BCP-47 | normalize `_` → `-` |
| `timezone` | `TimeZone.getDefault().id` | `TimeZone.current.identifier` | IANA on both |
| `deviceClass` | derived: `phone/tablet/tv/foldable` | derived: `phone/pad` | heuristic from smallest width |
| `isEmulator` / `isSimulator` | `Build.FINGERPRINT`/`PRODUCT`/`HARDWARE` heuristics | `TARGET_OS_SIMULATOR` + `SIMULATOR_DEVICE_NAME` | context only, never risk |

Never read, on either platform (§14): IMEI, IMSI, SIM serial, MAC address, Wi-Fi SSID,
Bluetooth identifiers, phone number, contacts, clipboard, photos, SMS, call history, GPS,
advertising ID, hardware serial, `Settings.Secure.ANDROID_ID`, `identifierForVendor`.
`identifierForVendor` is called out explicitly because it is the reflex choice for an iOS
installation id and it is a **cross-app, vendor-scoped device identifier** — precisely the
persistent-device-fingerprint behavior §15 forbids. We generate a random UUID instead.

## 12. Debug output

`DebugSnapshot` (debug builds only; the public API must not depend on it, §87):

```
classification, automationScore, confidence, gestureCount, totalGesturesObserved,
classificationReason,
signals:    { timing, repetition, trajectory, coordinate, environment } each { value, availability }
subFeatures: per-signal named values with availability
contextFlags: { isEmulator, accessibilityActive, pressureCapable, areaCapable, areaResolved }
              — this set is also transmitted (§10) into an `additionalProperties: false` object,
                so adding a key here without adding it to `telemetry.schema.json` rejects every
                report. Both ports assert the two sets agree.
config, modelVersion, specVersion
```

## Appendix A — parity test contract

`shared/test-vectors/*.json` (schema: `shared/schemas/test-vector.schema.json`) each contain a
synthetic sample stream, a config, and expectations. Both ports must:

1. feed samples through the real gesture builder and engine — no test-only shortcut path;
2. match `expected.classification` exactly;
3. match `expected.signals.*`, `automationScore`, `confidence` within **±0.001** where the
   vector pins exact values, and fall inside `[min, max]` where it pins a range;
4. match `expected.availability.*` exactly.

Vectors pin exact values only where this document determines them unambiguously. Where a
value depends on a constant likely to be recalibrated, the vector pins a **range** and the
classification, so recalibration does not require regenerating every vector.

## Appendix B — false-positive regression suite

These vectors MUST NOT yield `AUTOMATION`. A change that breaks any of them is rejected
regardless of how much true-positive detection it adds (§48, §117 of the brief).

| Vector | Why it is dangerous | Measured score | Result |
|---|---|---|---|
| `fp-metronomic-human` | human at a steady tempo — `timing` saturates to 0.58 on its own | 0.207 | HUMAN |
| `fp-fast-human-tapper` | very fast rhythmic tapping — the classic auto-clicker lookalike | 0.189 | HUMAN |
| `fp-repeated-scrolling` | repeated same-direction feed scrolling — the hardest adversary for the replay override | 0.177 | HUMAN |
| `fp-same-button-32x` | 32 taps on one target — position similarity ≈ 1.0 throughout | 0.137 | HUMAN |
| `fp-sparse-sampling` | 3 samples per swipe — `trajectory` must become UNAVAILABLE, not confident | 0.054 | HUMAN |
| `fp-no-pressure-device` | no pressure reported at all — must score as if the signal did not exist | 0.059 | HUMAN |
| `fp-game-player` | rapid straight flicks — high path efficiency is intrinsic to the gesture | 0.048 | HUMAN |
| `fp-accessibility-user` | assistive-service-synthesized touches — genuinely indistinguishable from a script | 0.305 | UNKNOWN |

Every one of these is a case where a single signal legitimately saturates, so collectively
they are the test suite for the corroboration gate. The worst human score measured is 0.207
against a `humanThreshold` of 0.30 and an `automationThreshold` of 0.75.

`fp-accessibility-user` is the only one that does not reach `HUMAN`, and that is the intended
outcome rather than a near-miss: synthesized assistive input is not behaviorally interpretable
by this engine, so `UNKNOWN` is the truthful answer. It is protected three times over — by the
corroboration gate, by the §7.1 confidence damping, and by the §6.3 accessibility exclusion,
which keeps its `automationScore` at 0.305 rather than letting the fixed-hold override raise it
to 0.90. Its `durationCv` is 0.0000: it is the hardest adversary for §6.3 by a wide margin, and
the only reason it is safe is that the exclusion is explicit.

### Measured detection coverage

Same engine, same constants, run over the automation scenarios:

| Vector | Threat | Score | Caught by | Result |
|---|---|---|---|---|
| `bot-fixed-taps` | basic auto clicker / `adb shell input tap` | 1.000 | graded score | AUTOMATION |
| `bot-linear-swipes` | scripted linear drags (UIAutomator/XCUITest) | 0.956 | graded score | AUTOMATION |
| `bot-record-replay` | record/replay tooling | 0.900 | §6.2 replay | AUTOMATION |
| `bot-jittered-taps` | human-like randomized automation | 0.900 | §6.3 fixed hold | AUTOMATION |
| `bot-appium-taps` | Appium/XCUITest suite on distinct UI targets | 0.900 | §6.3 fixed hold | AUTOMATION |

`bot-jittered-taps` was a **known miss** at 0.730 until `modelVersion` 1.2.0. It randomises
coordinates and sleeps well enough that only `repetition` saturates, and lowering
`automationThreshold` to reach 0.730 would have moved `fp-metronomic-human` and
`fp-fast-human-tapper` closer to the boundary, which §48 forbids. §6.3 catches it instead
without touching a threshold, because the quantity it never randomised was the press duration.

`bot-appium-taps` is the vector §6.3 was written for, and the reason it is pinned: its
`timing` reads 0.505, `repetition` 0.0, `coordinate` 0.0, `trajectory` UNKNOWN and
`environment` 0.600 — the `areaCv` cap, its only available sub-feature. `strongSignalCount` is
**zero**, so the graded path and the §6.1 gate both still say "human" at a raw 0.258. If a
future change makes this vector pass through the graded score, the override has stopped being
tested.

`fp-quantized-area-device` and `fp-single-area-bucket-device` pin the two halves of the §5.5 area
guard, both modelled on the same measured handset. The first is a real hand on coarse hardware:
ungated, `areaFlat` reaches 0.9 and drives `environment` to 0.45 against the user; with
`areaResolved` it is 0.000. The second is a real hand on hardware with a single area bucket,
which is indistinguishable from injection by area alone: uncapped it reads 0.950 — a strong
signal, and §6.1 needs only two — and the cap holds it at 0.600.

## Appendix C — reference material

`threathunterX/gesture-fingerprint` (Apache-2.0, Python) was reviewed as **conceptual
reference only**. No code was copied, adapted, or translated; this specification and both
implementations are original. The empirical distributions it publishes — human swipe-velocity
fluctuation ≈ 0.51 vs scripts ≈ 0, human pressure CV ≈ 0.23 vs scripts ≈ 0, human path
redundancy ≈ 4.8 %, zero contact area for injected events, and the ≥ 30 swipe / ≥ 50 tap
minimum for formal classification — are used as calibration anchors for the constants above
and are cited as facts about touch behavior, not as licensed material. Its Apache-2.0 terms
are compatible with this project's Apache-2.0 licence should any code ever be incorporated,
in which case `NOTICE` attribution would be required.

Its rule-based multi-dimensional cross-validation approach independently corroborates the
corroboration gate in §6.1; its device-specific calibration requirement independently
corroborates the calibration caveat at the top of this document.
