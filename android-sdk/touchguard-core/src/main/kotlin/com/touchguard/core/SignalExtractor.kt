package com.touchguard.core

import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.min

/**
 * The five signals of detection-spec.md section 5.
 *
 * Every constant here is a documented starting value, and every one of them lives in this one
 * place so a recalibration is a visible diff. Each function returns a [SignalValue] whose
 * availability is honest: when the input was too thin to measure something, the answer is
 * UNKNOWN/UNAVAILABLE, never a risk number. Absence must never look like guilt.
 */
internal object SignalExtractor {

    // ---- 5.1 timing ------------------------------------------------------------------------

    const val INTERVAL_CV_REF = 0.35
    const val DURATION_CV_REF = 0.25
    const val INTERVAL_ENTROPY_REF = 0.60
    val QUANT_GRIDS_MS = intArrayOf(5, 10, 16, 20, 25, 32, 50, 100)
    const val IDLE_GAP_MAX_S = 60.0
    const val TIMING_MIN_GESTURES = 4
    const val TIMING_MIN_INTERVALS = 3
    const val TIMING_MIN_DURATIONS = 3
    const val ENTROPY_BINS = 16

    /**
     * Sub-feature weights are ordered by **how hard the quantity is to forge**, not by how
     * obvious it looks. Randomising sleep durations is one line of script, so `intervalCv` —
     * the most intuitive timing tell — is the least trustworthy. Varying the finger-down
     * duration of an injected tap requires control the automation frameworks in the threat
     * model do not expose, so `durationCv` carries the most weight.
     */
    const val W_INTERVAL_CV = 0.20
    const val W_QUANTIZATION = 0.30
    const val W_INTERVAL_ENTROPY = 0.15
    const val W_DURATION_CV = 0.35

    fun timing(gestures: List<Gesture>, detail: SignalDetails): SignalValue {
        if (gestures.size < TIMING_MIN_GESTURES) return SignalValue.unknown

        val intervals = ArrayList<Double>(gestures.size)
        for (j in 0 until gestures.size - 1) {
            val gap = gestures[j + 1].tStart - gestures[j].tEnd
            // Idle gaps are not behavior: a user who put the phone down for five minutes has
            // not told us anything about how they touch the screen.
            if (gap >= 0.0 && gap <= IDLE_GAP_MAX_S) intervals.add(gap)
        }
        val durations = ArrayList<Double>(gestures.size)
        for (g in gestures) {
            if (g.type == GestureType.TAP || g.type == GestureType.DOUBLE_TAP) {
                durations.add(g.duration)
            }
        }

        // Term order is fixed because it fixes the summation order, and therefore parity.
        val terms = ArrayList<Term>(4)

        if (intervals.size >= TIMING_MIN_INTERVALS) {
            val c = Primitives.cv(intervals)
            if (c != null) {
                val risk = Primitives.clamp01(1.0 - c / INTERVAL_CV_REF)
                terms.add(Term(W_INTERVAL_CV, risk))
                detail.put("intervalCv", c)
                detail.put("intervalCvRisk", risk)
            }

            val ms = ArrayList<Double>(intervals.size)
            for (i in intervals) ms.add(Math.round(i * 1000.0).toDouble())

            // Catches the *jittered* script that intervalCv misses: sleep(choice(100,200,300))
            // has a healthy CV, but every interval still lands on a 100 ms grid.
            var bestQ = -1.0
            for (grid in QUANT_GRIDS_MS) {
                val g = grid.toDouble()
                val rs = ArrayList<Double>(ms.size)
                for (v in ms) {
                    val m = v % g
                    rs.add(min(m, g - m) / g)
                }
                val q = 1.0 - 2.0 * Primitives.mean(rs)
                if (q > bestQ) bestQ = q
            }
            val quantRisk = Primitives.clamp01((bestQ - 0.5) / 0.5)
            terms.add(Term(W_QUANTIZATION, quantRisk))
            detail.put("quantization", bestQ)
            detail.put("quantizationRisk", quantRisk)

            val counts = IntArray(ENTROPY_BINS)
            for (v in ms) counts[intervalEntropyBin(v)]++
            val hn = Primitives.normalizedEntropy(counts, ms.size, ENTROPY_BINS)
            val entRisk = Primitives.clamp01(1.0 - hn / INTERVAL_ENTROPY_REF)
            terms.add(Term(W_INTERVAL_ENTROPY, entRisk))
            detail.put("intervalEntropy", hn)
            detail.put("intervalEntropyRisk", entRisk)
        }

        if (durations.size >= TIMING_MIN_DURATIONS) {
            val c = Primitives.cv(durations)
            if (c != null) {
                val risk = Primitives.clamp01(1.0 - c / DURATION_CV_REF)
                terms.add(Term(W_DURATION_CV, risk))
                detail.put("durationCv", c)
                detail.put("durationCvRisk", risk)
            }
        }

        val value = Primitives.weightedMean(terms) ?: return SignalValue.unknown
        return SignalValue.available(value)
    }

    /** 16 log-spaced bins over [10 ms, 10 s]: `10 ms · 1000^(i/16)`. */
    internal fun intervalEntropyBin(vMs: Double): Int {
        if (vMs < 10.0) return 0
        if (vMs >= 10_000.0) return ENTROPY_BINS - 1
        val idx = floor(ln(vMs / 10.0) / ln(1000.0) * ENTROPY_BINS.toDouble()).toInt()
        return if (idx < 0) 0 else if (idx > ENTROPY_BINS - 1) ENTROPY_BINS - 1 else idx
    }

    // ---- 5.2 repetition --------------------------------------------------------------------

    const val SHAPE_REF = 0.35
    const val POSITION_REF = 0.05
    const val DURATION_REL_REF = 0.30
    const val VELOCITY_REL_REF = 0.30
    const val DUP_SIMILARITY = 0.90
    const val DUP_FRACTION_REF = 0.30
    const val REPETITION_MEAN_FLOOR = 0.55
    const val REPETITION_MEAN_SPAN = 0.35
    const val REPETITION_WINDOW = 20
    const val REPETITION_MIN_PAIRS = 6

    const val W_SHAPE = 0.40
    const val W_POSITION = 0.25
    const val W_DURATION = 0.20
    const val W_VELOCITY = 0.15

    fun repetition(gestures: List<Gesture>, spatialOk: Boolean, detail: SignalDetails): SignalValue {
        if (!spatialOk) return SignalValue.unavailable

        val window = gestures.takeLast(REPETITION_WINDOW)

        // Grouped by type, and the groups are visited in ascending type-name order so the
        // similarity list is accumulated in a fixed sequence — again, parity.
        val byType = LinkedHashMap<GestureType, MutableList<Gesture>>()
        for (g in window) byType.getOrPut(g.type) { ArrayList() }.add(g)
        val types = byType.keys.sortedBy { it.name }

        val sims = ArrayList<Double>()
        var totalGestures = 0
        var duplicatedGestures = 0

        for (type in types) {
            val group = byType.getValue(type)
            totalGestures += group.size
            val isPath = type.isPath
            val dupFlags = BooleanArray(group.size)
            val shapes: List<Path32>? = if (isPath) {
                group.map { Paths.shapeNormalize(Paths.resample32(it.xs, it.ys)) }
            } else {
                null
            }

            for (i in group.indices) {
                for (j in i + 1 until group.size) {
                    val a = group[i]
                    val b = group[j]
                    val terms = ArrayList<Term>(4)
                    val dPos: Double

                    if (isPath && shapes != null) {
                        val dShape = Paths.meanPointDistance(shapes[i], shapes[j])
                        terms.add(Term(W_SHAPE, Primitives.clamp01(1.0 - dShape / SHAPE_REF)))
                        val na = a.sampleCount
                        val nb = b.sampleCount
                        dPos = 0.5 * (
                            Primitives.dist(a.xs[0], a.ys[0], b.xs[0], b.ys[0]) +
                                Primitives.dist(a.xs[na - 1], a.ys[na - 1], b.xs[nb - 1], b.ys[nb - 1])
                            )
                        val va = if (a.duration > 0.0) a.pathLength / a.duration else 0.0
                        val vb = if (b.duration > 0.0) b.pathLength / b.duration else 0.0
                        terms.add(
                            Term(
                                W_VELOCITY,
                                Primitives.clamp01(1.0 - Primitives.relDiff(va, vb) / VELOCITY_REL_REF),
                            ),
                        )
                    } else {
                        dPos = if (a.sampleCount > 0 && b.sampleCount > 0) {
                            Primitives.dist(a.xs[0], a.ys[0], b.xs[0], b.ys[0])
                        } else {
                            1.0
                        }
                    }

                    terms.add(Term(W_POSITION, Primitives.clamp01(1.0 - dPos / POSITION_REF)))
                    terms.add(
                        Term(
                            W_DURATION,
                            Primitives.clamp01(
                                1.0 - Primitives.relDiff(a.duration, b.duration) / DURATION_REL_REF,
                            ),
                        ),
                    )

                    val s = Primitives.weightedMean(terms)
                    if (s != null) {
                        sims.add(s)
                        // Duplicate status is claimed for PATH pairs only. A tap pair offers
                        // just two comparable dimensions (position, duration), and across the
                        // hundreds of pairs a long session produces, genuine human taps
                        // coincidentally match on both often enough to flag a real user who
                        // pressed one button 32 times. A path pair must also agree on shape
                        // and velocity. Four agreeing dimensions is evidence; two is chance.
                        if (isPath && s >= DUP_SIMILARITY) {
                            dupFlags[i] = true
                            dupFlags[j] = true
                        }
                    }
                }
            }
            for (f in dupFlags) if (f) duplicatedGestures++
        }

        if (sims.size < REPETITION_MIN_PAIRS) return SignalValue.unknown

        val m = Primitives.mean(sims)
        // Fraction of GESTURES with at least one near-duplicate partner — not of pairs. A replay
        // tool cycling a library of 5 recordings across 20 gestures yields only ~16% duplicate
        // *pairs*, and that figure keeps falling as the library grows, so a pair-fraction
        // threshold is defeated by simply recording more. The same session has 100% duplicated
        // *gestures*, which is invariant to library size.
        val dupGestureFraction = duplicatedGestures.toDouble() / totalGestures

        // max(), not a blend: a replay firing 5 identical gestures among 20 varied ones barely
        // moves the mean but saturates the duplicate fraction.
        val value = kotlin.math.max(
            Primitives.clamp01((m - REPETITION_MEAN_FLOOR) / REPETITION_MEAN_SPAN),
            Primitives.clamp01(dupGestureFraction / DUP_FRACTION_REF),
        )
        detail.put("pairs", sims.size.toDouble())
        detail.put("meanSimilarity", m)
        detail.put("dupGestureFraction", dupGestureFraction)
        return SignalValue.available(value)
    }

    // ---- 5.3 trajectory --------------------------------------------------------------------

    const val PATH_EFFICIENCY_FLOOR = 0.97
    const val PATH_EFFICIENCY_SPAN = 0.03
    const val VELOCITY_CV_REF = 0.35
    const val PATH_DEVIATION_REF = 0.025
    const val MICRO_TURN_RAD = 0.35
    const val MICRO_COUNT_REF = 3.0
    const val JERK_CV_REF = 0.60
    const val TRAJ_MIN_SAMPLES = 6
    const val TRAJ_MIN_GESTURES = 3
    const val JERK_MIN_SAMPLES = 8
    const val MICRO_MIN_SAMPLES = 12

    const val W_PATH_EFFICIENCY = 0.30
    const val W_VELOCITY_CV = 0.30
    const val W_PATH_DEVIATION = 0.20
    const val W_MICRO_CORRECTION = 0.10
    const val W_JERK = 0.10

    fun trajectory(gestures: List<Gesture>, spatialOk: Boolean, detail: SignalDetails): SignalValue {
        if (!spatialOk) return SignalValue.unavailable

        val candidates = gestures.filter { it.type.isPath }
        if (candidates.size < TRAJ_MIN_GESTURES) return SignalValue.unknown

        val medSamples = Primitives.median(candidates.map { it.sampleCount.toDouble() })
        detail.put("medianSampleCount", medSamples)
        if (medSamples < TRAJ_MIN_SAMPLES) {
            // Android coalesces MOVE events under load, and some devices deliver 2–3 points for
            // a real human swipe. Straightness and velocity variance computed on 3 points look
            // exactly like a scripted linear drag. When the sampling is too sparse to tell the
            // difference, the honest answer is "no signal" — not "looks robotic".
            return SignalValue.unavailable
        }

        val participating = candidates.filter { it.sampleCount >= TRAJ_MIN_SAMPLES }
        if (participating.size < TRAJ_MIN_GESTURES) return SignalValue.unknown

        val perGesture = ArrayList<Double>(participating.size)
        for (g in participating) {
            val terms = ArrayList<Term>(5)
            val l = g.pathLength
            val s = g.straightDistance

            if (l > 0.0) {
                terms.add(
                    Term(
                        W_PATH_EFFICIENCY,
                        Primitives.clamp01((s / l - PATH_EFFICIENCY_FLOOR) / PATH_EFFICIENCY_SPAN),
                    ),
                )
            }

            val speeds = ArrayList<Double>(g.sampleCount)
            for (i in 0 until g.sampleCount - 1) {
                val dt = g.times[i + 1] - g.times[i]
                if (dt > 0.0) {
                    speeds.add(Primitives.dist(g.xs[i], g.ys[i], g.xs[i + 1], g.ys[i + 1]) / dt)
                }
            }
            if (speeds.size >= 3) {
                val c = Primitives.cv(speeds)
                if (c != null) terms.add(Term(W_VELOCITY_CV, Primitives.clamp01(1.0 - c / VELOCITY_CV_REF)))
            }

            if (g.sampleCount >= TRAJ_MIN_SAMPLES && s > 0.0) {
                val dev = Paths.meanPerpDeviation(g.xs, g.ys)
                if (dev != null) {
                    terms.add(
                        Term(
                            W_PATH_DEVIATION,
                            Primitives.clamp01(1.0 - (dev / s) / PATH_DEVIATION_REF),
                        ),
                    )
                }
            }

            // Requires >= 12 samples: "no direction reversals were observed" is only evidence of
            // machine-like motion if the sampling was dense enough to have observed one. Below
            // that the term is dropped rather than defaulting to risk 1.0.
            if (g.sampleCount >= MICRO_MIN_SAMPLES) {
                val angles = ArrayList<Double>(g.sampleCount)
                for (i in 0 until g.sampleCount - 1) {
                    if (Primitives.dist(g.xs[i], g.ys[i], g.xs[i + 1], g.ys[i + 1]) > 0.0) {
                        angles.add(
                            Primitives.atan2d(g.ys[i + 1] - g.ys[i], g.xs[i + 1] - g.xs[i]),
                        )
                    }
                }
                if (angles.size >= 2) {
                    var micro = 0
                    for (i in 0 until angles.size - 1) {
                        val d = kotlin.math.abs(Primitives.wrapAngle(angles[i + 1] - angles[i]))
                        if (d > MICRO_TURN_RAD) micro++
                    }
                    val risk = if (micro == 0) 1.0 else Primitives.clamp01(1.0 - micro / MICRO_COUNT_REF)
                    terms.add(Term(W_MICRO_CORRECTION, risk))
                }
            }

            if (g.sampleCount >= JERK_MIN_SAMPLES && speeds.size >= 3) {
                val accels = ArrayList<Double>(speeds.size)
                for (i in 0 until speeds.size - 1) {
                    val dt = g.times[i + 2] - g.times[i + 1]
                    if (dt > 0.0) accels.add((speeds[i + 1] - speeds[i]) / dt)
                }
                if (accels.size >= 2) {
                    val c = Primitives.cv(accels)
                    if (c != null) terms.add(Term(W_JERK, Primitives.clamp01(1.0 - c / JERK_CV_REF)))
                }
            }

            val v = Primitives.weightedMean(terms)
            if (v != null) perGesture.add(v)
        }

        if (perGesture.size < TRAJ_MIN_GESTURES) return SignalValue.unknown
        detail.put("gestures", perGesture.size.toDouble())
        // Median, not mean, so one genuinely straight human flick among ten curved ones cannot
        // drag the signal up on its own.
        return SignalValue.available(Primitives.median(perGesture))
    }

    // ---- 5.4 coordinate --------------------------------------------------------------------

    /** ≈1.7 px on a 1440×3120 screen: this detects bit-identical injected coordinates, not
     *  "the user pressed the same button". Human finger placement varies by far more. */
    const val EXACT_REPEAT_TOL_DU = 0.0005
    const val EXACT_REPEAT_REF = 0.50
    const val SPATIAL_ENTROPY_REF = 0.70
    const val COORD_MIN_GESTURES = 6
    const val GRID_X = 16
    const val GRID_Y = 32

    const val W_EXACT_REPEAT = 0.55
    const val W_SPATIAL_ENTROPY = 0.45

    fun coordinate(
        gestures: List<Gesture>,
        screen: ScreenGeometry,
        detail: SignalDetails,
    ): SignalValue {
        if (!screen.spatialOk) return SignalValue.unavailable

        val startsX = ArrayList<Double>(gestures.size)
        val startsY = ArrayList<Double>(gestures.size)
        for (g in gestures) {
            if (g.sampleCount > 0) {
                startsX.add(g.xs[0])
                startsY.add(g.ys[0])
            }
        }
        val n = startsX.size
        if (n < COORD_MIN_GESTURES) return SignalValue.unknown

        var repeats = 0
        for (i in 0 until n) {
            for (j in 0 until i) {
                if (Primitives.dist(startsX[i], startsY[i], startsX[j], startsY[j]) <= EXACT_REPEAT_TOL_DU) {
                    repeats++
                    break
                }
            }
        }
        val rate = repeats.toDouble() / n

        // Grid binning is the one place normalized (anisotropic) space is correct: the grid is
        // defined on the screen rectangle, not on distances.
        val counts = IntArray(GRID_X * GRID_Y)
        for (i in 0 until n) {
            val nx = startsX[i] * screen.diagonal / screen.width
            val ny = startsY[i] * screen.diagonal / screen.height
            var bx = floor(nx * GRID_X).toInt()
            var by = floor(ny * GRID_Y).toInt()
            if (bx < 0) bx = 0 else if (bx > GRID_X - 1) bx = GRID_X - 1
            if (by < 0) by = 0 else if (by > GRID_Y - 1) by = GRID_Y - 1
            counts[by * GRID_X + bx]++
        }
        val hn = Primitives.normalizedEntropy(counts, n, GRID_X * GRID_Y)

        val value = Primitives.weightedMean(
            listOf(
                Term(W_EXACT_REPEAT, Primitives.clamp01(rate / EXACT_REPEAT_REF)),
                Term(W_SPATIAL_ENTROPY, Primitives.clamp01(1.0 - hn / SPATIAL_ENTROPY_REF)),
            ),
        )
        detail.put("exactRepeatRate", rate)
        detail.put("spatialEntropy", hn)
        return if (value == null) SignalValue.unknown else SignalValue.available(value)
    }

    // ---- 5.5 environment (capability-gated) ------------------------------------------------

    const val PRESSURE_CV_REF = 0.23
    const val FLAT_FRACTION_REF = 0.50
    const val ENV_WINDOW = 20

    const val W_PRESSURE_FLAT = 0.50
    const val W_PRESSURE_CV = 0.30
    const val W_AREA_FLAT = 0.20

    /**
     * Flat pressure and zero contact area indicate injected input — but only if the device can
     * report otherwise. Many real devices report a constant pressure of exactly 1.0 and a size
     * of 0 for every genuine touch, simply because they have no sensing. "Constant pressure"
     * alone cannot distinguish *injected event* from *device without a pressure sensor*, and
     * penalising the latter is forbidden.
     *
     * So the signal is gated on the device proving, in this session, that it can measure the
     * thing. If it never proves it, the signal is UNAVAILABLE and its weight renormalizes away.
     */
    fun environment(gestures: List<Gesture>, detail: SignalDetails): SignalValue {
        var pressureCapable = false
        var areaCapable = false
        for (g in gestures) {
            val ps = collectPresent(g.pressures)
            if (ps.size >= 2) {
                val s = Primitives.sd(ps)
                if (s != null && s > 0.0) pressureCapable = true
            }
            for (m in g.majors) {
                if (!m.isNaN() && m > 0.0) { areaCapable = true; break }
            }
        }
        detail.put("pressureCapable", pressureCapable)
        detail.put("areaCapable", areaCapable)

        if (!pressureCapable && !areaCapable) return SignalValue.unavailable

        val window = gestures.takeLast(ENV_WINDOW)
        val terms = ArrayList<Term>(3)

        if (pressureCapable) {
            var flat = 0
            var considered = 0
            val allPressures = ArrayList<Double>()
            for (g in window) {
                val ps = collectPresent(g.pressures)
                allPressures.addAll(ps)
                if (ps.size >= 3) {
                    considered++
                    val s = Primitives.sd(ps)
                    if (s != null && s == 0.0) flat++
                }
            }
            if (considered > 0) {
                val frac = flat.toDouble() / considered
                terms.add(Term(W_PRESSURE_FLAT, Primitives.clamp01(frac / FLAT_FRACTION_REF)))
                detail.put("pressureFlatFraction", frac)
            }
            val c = Primitives.cv(allPressures)
            if (c != null) {
                terms.add(Term(W_PRESSURE_CV, Primitives.clamp01(1.0 - c / PRESSURE_CV_REF)))
                detail.put("pressureCv", c)
            }
        }

        if (areaCapable) {
            var flat = 0
            var considered = 0
            for (g in window) {
                val ms = collectPresent(g.majors)
                if (ms.size >= 3) {
                    considered++
                    val s = Primitives.sd(ms)
                    if (s != null && s == 0.0) flat++
                }
            }
            if (considered > 0) {
                val frac = flat.toDouble() / considered
                terms.add(Term(W_AREA_FLAT, Primitives.clamp01(frac / FLAT_FRACTION_REF)))
                detail.put("areaFlatFraction", frac)
            }
        }

        val value = Primitives.weightedMean(terms) ?: return SignalValue.unavailable
        return SignalValue.available(value)
    }

    /** NaN means "the platform did not report this", which is not the same as zero. */
    private fun collectPresent(values: DoubleArray): List<Double> {
        val out = ArrayList<Double>(values.size)
        for (v in values) if (!v.isNaN()) out.add(v)
        return out
    }
}
