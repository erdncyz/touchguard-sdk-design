# How Detection Works

A readable tour of the engine. **`shared/detection-spec.md` is normative** — every formula,
threshold and tolerance lives there, and where this document and the spec disagree, the spec
wins. Read this first, then the spec when you need the exact arithmetic.

## The shape of the problem

Humans are noisy in specific ways. We do not tap at exactly 100 ms intervals, we do not press for
exactly 50 ms every time, our swipes bow rather than run straight, our fingers accelerate and
decelerate, we overshoot and correct, our finger pressure and contact area drift. Automation is
regular in specific ways — usually because nobody wrote code to make it irregular.

Detection is therefore not "is this touch a bot?" — a single touch carries almost no information.
It is: *across a window of gestures, is the variability structure consistent with a person?*

Two rules follow, and they are enforced structurally rather than left to good intentions:

- **Never decide on one touch.** Below `minimumGestures` (default 3), the answer is `UNKNOWN` —
  and in practice nothing is classified before the 4th gesture, because that is the first count at
  which any behavioral signal has enough input for the confidence floor to be cleared.
- **Never decide on one signal.** At least two independent signals must independently exceed 0.70
  before `AUTOMATION` is reachable at all.

## Coordinate space: diagonal units

All spatial math happens in **u-space**, where the screen diagonal equals 1.0 and both axes are
divided by the same diagonal length. This makes it isotropic — a 45° swipe is the same length
whichever way it points — and device-independent, so "tolerance 0.0005 du" means the same physical
thing on a 5" phone and a 13" tablet. Thresholds calibrated on one device transfer to another.

If screen size is unavailable, every spatial signal becomes `UNAVAILABLE` rather than falling back
to raw pixels, because a pixel threshold means nothing across devices.

## Gestures

Samples are segmented on pointer-down/pointer-up into gestures, typed as `TAP`, `LONG_PRESS`,
`SWIPE`, `SCROLL`, `MULTI_TOUCH` or `UNKNOWN` (spec §2.2). Cancelled gestures are excluded from
everything — they are not evidence, and including them would let a rage-quit look like a bot.

## The five signals

Each produces a risk value in `[0, 1]` plus a tri-state availability. **A missing signal never
raises risk** — its weight is removed and the rest renormalize. "We couldn't measure this" and
"this looks like a bot" must never be the same number.

| Signal | Weight | Asks |
|---|---|---|
| `timing` | 0.28 | Is the rhythm too regular, or quantized to a grid? |
| `repetition` | 0.28 | Are gestures near-duplicates of each other? |
| `trajectory` | 0.22 | Are paths too straight, too smooth, too constant-velocity? |
| `coordinate` | 0.12 | Do touches land at repeated points, in too few places? |
| `environment` | 0.10 | Are pressure and contact area implausibly invariant? |

### timing (0.28)

Four sub-features, weighted by *how hard each is to forge*:

- `durationCv` **0.35** — variability of press duration. The heaviest weight, because press
  duration is the thing script authors forget: a jittered clicker almost always still holds for a
  constant 50 ms.
- `intervalQuantization` **0.30** — tests whether inter-touch intervals cluster on a grid from
  `{5, 10, 16, 20, 25, 32, 50, 100}` ms. Catches `sleep(0.1)` and
  `sleep(random.choice([0.1, 0.2]))` alike, since both land on the 100 ms grid.
- `intervalCv` **0.20** — variability of the intervals themselves. Cheap for an attacker to defeat,
  hence the lowest weight of the three deterministic features.
- `intervalEntropy` **0.15** — Shannon entropy of the interval distribution, normalized by
  `log2(min(n, B))`.

### repetition (0.28)

Compares every pair of gestures in the window on four dimensions: resampled shape (0.40), start
position (0.25), duration (0.20), and velocity profile (0.15). Shape comparison resamples each path
to 32 equal-arc-length points and normalizes by centroid and RMS extent, so it matches *form*
independent of where and how large the gesture was.

A pair counts as a **duplicate** at similarity ≥ 0.90 **and only when both are path gestures.**
That restriction is load-bearing: a pair of taps offers only two comparable dimensions (position,
duration), and across the ~500 pairs a human generates by pressing one button 32 times,
coincidental double-matches are inevitable. Four agreeing dimensions is evidence; two is chance.

The reported quantity is `dupGestureFraction` — the fraction of *gestures* having at least one
duplicate partner — not the fraction of *pairs*. Pair fraction dilutes as a replay library grows
(5 recordings × 4 replays gives only 30 duplicate pairs out of 190), which would let an attacker
evade detection simply by recording more. Gesture fraction is invariant to library size.

### trajectory (0.22)

- `pathEfficiency` 0.30 — `straightLineDistance / pathLength`. Human swipes bow; scripted drags
  don't.
- `velocityCv` 0.30 — humans ease in and out; interpolation is constant-velocity.
- `pathDeviation` 0.20 — mean perpendicular distance from the first→last chord, over the 32-point
  resampling. Chosen specifically because it is invariant to sampling rate; an earlier
  per-segment curvature formulation shrank as sampling got finer, which made a sparsely-sampled
  human swipe read as *more* robotic. `fp-sparse-sampling` guards against that regression.
- `microCorrection` 0.10 — overshoot-and-return reversals, requires ≥ 12 samples.
- `jerk` 0.10 — requires ≥ 8 samples.

The signal is the **median** across gestures, not the mean, so one unusual swipe cannot carry a
verdict. If the median sample count is below 6, the entire signal is `UNAVAILABLE`.

### coordinate (0.12)

- `exactRepeat` 0.55 — fraction of touches landing within 0.0005 du (≈ 1.7 px on a 1080p phone) of
  another. Injected coordinate-addressed automation repeats exactly; fingers do not.
- `spatialEntropy` 0.45 — normalized Shannon entropy over a 16×32 grid.

Weighted low on purpose: legitimate UIs concentrate touches (a keyboard, a "next" button), so
spatial concentration is weak evidence.

### environment (0.10)

Flat pressure and zero contact area indicate injected events — *but only if the device can report
otherwise.* The signal is **capability-gated**: it contributes only after the device has
demonstrated in-session that its pressure or contact-area values actually vary. A device with no
pressure sensor yields `UNAVAILABLE`, never risk. This is the difference between "no sensor" and
"synthetic event", and conflating them would penalize entire device families.

Contact area gets two further guards, both of them the result of measuring a real handset rather
than reasoning about one (see [measurement-harness.md](measurement-harness.md)):

- **`areaFlat` requires resolvable steps.** On the measured iPhone, `majorRadius` for a finger is
  quantized to multiples of ≈ 12.1 pt — the whole session produced only 12.104 and 24.208. A real
  swipe therefore sits on one step and reads `sd == 0` *exactly*, so "the contact patch never
  changed" was true of a hand, not just a bot: unguarded it drove `environment` to 0.45 against a
  real user. The term now needs the window to span at least five resolvable steps before flatness
  counts as evidence.
- **`areaCv` is capped at 0.60 when it stands alone.** Constant area across gestures does separate
  injected input — 0.354 for a finger versus exactly 0.000 for XCUITest taps — but hardware that
  reports one area bucket for every touch looks identical, and one session cannot tell them apart.
  0.60 is below the 0.70 strong-signal threshold by construction, so the term can raise the graded
  score and corroborate, but never cast one of the two votes needed to accuse.

`isEmulator` is recorded as context and contributes **zero**.

## Fusion

```
rawScore = Σ(wᵢ · rᵢ) / Σ(wᵢ)     over AVAILABLE signals only
```

### The corroboration gate

```
strongCount = |{ i : AVAILABLE and rᵢ ≥ 0.70 }|
automationScore = strongCount ≥ 2 ? rawScore : min(rawScore, automationThreshold − 0.001)
```

This is the primary structural defence against false positives. A human at a steady tempo can
saturate `timing` all on their own — `fp-metronomic-human` reaches ~0.58 on that signal — and the
gate ensures that a single saturated dimension mathematically cannot produce `AUTOMATION`,
regardless of weights or future retuning.

### The decisive-evidence override

A weighted mean cannot express *"one dimension is conclusive."* Record/replay is exactly that
case: the replayed paths really were human, so timing (0.297) and trajectory (0.128) honestly read
innocent and average the conclusive repetition finding (1.000) down to 0.470 — `UNKNOWN`.

So two narrow overrides exist. The first (spec §6.2) has four simultaneous guards:

```
repetition AVAILABLE and repetition ≥ 0.95 and dupGestureFraction ≥ 0.60
  and pairCount ≥ 12 and gestureCount ≥ 8
    → automationScore = max(automationScore, 0.90)
```

The 0.60 duplicate-gesture threshold is calibrated against the hardest legitimate lookalike:
a human repeatedly scrolling a feed, which measures 0.10. A ~6× margin is the safety budget.

### The second override: machine-uniform tap hold

Tap-only injected input — an Appium or XCUITest suite tapping through a real app — defeats every
graded signal simultaneously, and each one is *honestly* wrong:

- `repetition` reads 0.0 and **cannot read otherwise**. Taps on different targets compare on
  position and duration only, so the arithmetic ceiling is `0.20/0.45 ≈ 0.444`, under the 0.55
  offset. Its 0.28 of weight votes "human" on a question it cannot answer.
- `trajectory` is UNKNOWN — no paths.
- `environment` is nearly mute — no force sensor, and a two-sample tap never meets `areaFlat`'s
  three-sample floor. Only `areaCv` survives, capped at 0.60, and it casts no strong-signal vote.
- The interval features read innocent because WebDriver round-trip latency is genuinely
  irregular. The script gets that for free.

The one thing left is the press duration, identical to the microsecond. But a saturated
`durationCv` is worth only `0.28 × 0.35 / 0.78 = 0.126` of the score, so the graded verdict on
`bot-appium-taps` is 0.258 — HUMAN, and *improving* for the attacker as the run gets longer.

```
timing AVAILABLE and durationCv ≤ 0.02 and durationCount ≥ 8
  and NOT accessibilityActive
    → automationScore = max(automationScore, 0.90)
```

Three measured margins back the 0.02, and the tightest is the one that matters: across 599
synthetic human tap sessions with event timestamps quantized to a 60 Hz refresh boundary — the
only plausible way a real hand could produce near-identical durations — the lowest CV observed
is 0.086, still 4.3× clear. `durationCount ≥ 8` is the other half: the human floor climbs with
sample count (0.035 at 4 taps, 0.112 at 8), and eight is where it clears 0.02 by ~6×.

**The accessibility exclusion is the load-bearing part.** An assistive service holds every tap
identically too — `fp-accessibility-user` measures `durationCv = 0.0000`, the single hardest
adversary this rule has. Confidence damping already blocks the *classification*, but the score
would still read 0.90, and a host app reading `automationScore` directly would act on it. So the
override does not fire at all when an assistive service is active.

It costs an attacker ±4 ms of hold jitter to defeat this, which is honest and documented rather
than papered over — see `docs/threat-model.md` T11.

Every number above is reproducible on hardware: `tools/measure_ios_touches.sh` drives a connected
iPhone with injected taps and prints the hold times, contact radii and the engine's own verdict, and
`tools/measure_android_touches.sh` does the same through UIAutomator on an attached handset. The
Android leg has not been run yet, which matters for one constant: `areaResolved`'s four-step
requirement is calibrated on the iPhone's radius grid, and Android's is very likely finer.
See [`docs/measurement-harness.md`](measurement-harness.md).

## Confidence

Confidence is computed **independently of the score** — it answers "how much do we know?", not
"how guilty is this?". It is the weighted geometric mean of:

- `sampleSufficiency` 0.40 — `gestureCount / 8`
- `signalCoverage` 0.25 — available weight over total weight
- `signalAgreement` 0.20 — `1 − 0.5·clamp01(sd / 0.50)`, bounded to `[0.5, 1.0]`
- `gestureDiversity` 0.15

The bound on `signalAgreement` matters: an unbounded term collapsed the geometric mean whenever
signals disagreed, which double-counted the corroboration requirement the gate already enforces
structurally, and blocked legitimate detections behind `LOW_CONFIDENCE`.

A high score with low confidence yields `UNKNOWN`. `automationScore = 0.91, confidence = 0.20` is
not an accusation; it is ignorance.

## Accessibility damping

With an assistive service active: `effectiveMinimumGestures` × 3, `confidence` × 0.5.

The damping lands on confidence, **not** on the score. Suppressing the score would relabel these
sessions `HUMAN` — a claim the engine has not earned, since assistive events genuinely are
synthetic. Lowering confidence produces `UNKNOWN`, which is the honest answer.

## Classification

```
gestureCount < effectiveMinimumGestures  → UNKNOWN (INSUFFICIENT_DATA)
confidence   < minimumConfidence         → UNKNOWN (LOW_CONFIDENCE)
automationScore ≥ automationThreshold    → AUTOMATION
automationScore ≤ humanThreshold         → HUMAN
otherwise                                → UNKNOWN (INCONCLUSIVE)
```

No threshold is hardcoded; all come from `TouchGuardConfig`. `UNKNOWN` is a first-class answer,
not an error, and a host app must never treat it as guilt.

## Calibration baseline

Measured by `shared/tools/probe.py` at default thresholds. Reproduce with
`python3 shared/tools/probe.py`.

| scenario | class | score | confidence |
|---|---|---|---|
| human-mixed | HUMAN | 0.019 | 0.995 |
| fp-quantized-area | HUMAN | 0.037 | 0.992 |
| fp-single-area-bucket | HUMAN | 0.119 | 0.944 |
| fp-same-button-32x | HUMAN | 0.137 | 0.909 |
| fp-repeated-scrolling | HUMAN | 0.177 | 0.877 |
| fp-fast-human-tapper | HUMAN | 0.189 | 0.904 |
| fp-metronomic-human | HUMAN | 0.207 | 0.791 |
| fp-accessibility-user | UNKNOWN | 0.305 | 0.376 |
| bot-appium-taps | AUTOMATION (§6.3) | 0.900 | 0.784 |
| bot-jittered-taps | AUTOMATION (§6.3) | 0.900 | 0.829 |
| bot-record-replay | AUTOMATION (§6.2) | 0.900 | 0.811 |
| bot-linear-swipes | AUTOMATION | 0.956 | 0.865 |
| bot-fixed-taps | AUTOMATION | 1.000 | 0.908 |
| boundary-3-taps | UNKNOWN (LOW_CONFIDENCE) | 0.003 | 0.298 |
| boundary-4-taps | HUMAN | 0.168 | 0.585 |

Worst human score is 0.207 against a `humanThreshold` of 0.30 — a 0.09 margin. **Zero false
positives across the guard suite.**

`bot-jittered-taps` was a documented miss at 0.730 until the §6.3 override. Lowering
`automationThreshold` to reach it would have compressed the margin protecting
`fp-metronomic-human` and `fp-fast-human-tapper`, and the false-positive priority makes that
trade unacceptable — so the fix was a new evidence rule, not a threshold change. Every guard
score in the table above is byte-identical before and after. See `docs/threat-model.md` T11.

## Why thresholds are configuration, not constants

Every number above lives in `TouchGuardConfig`. These defaults are calibrated against *synthetic*
scenarios generated by a deterministic LCG — a reasonable, reproducible starting point, not field
data. Real calibration requires production traffic from real users on real devices, which this
repository does not have. Integrators with that data should retune, and the
`shared/tools/probe.py` workbench exists so they can see what a change does to every scenario
before shipping it.

## Cross-platform parity

Kotlin and Swift are **independent transcriptions of the spec**, not translations of each other,
and both must agree with the shared vectors to ±0.001. Getting there requires discipline about
floating point: fixed ascending summation order, `ln(x) / ln(2)` rather than the platform `log2`,
sample standard deviation with `n − 1`, and no reliance on library-specific rounding.

`shared/tools/reference_engine.py` is a third, independent transcription used to *generate* the
vectors' expected values — so the numbers the native suites assert against come from the
specification, not from whichever implementation was written first. It is a specification oracle;
it is not shipped and is not a supported implementation.
