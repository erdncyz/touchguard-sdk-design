"""
TouchGuard reference engine — an executable transcription of shared/detection-spec.md.

Purpose
-------
1. Validate the specification's arithmetic before two native ports are written against it.
2. Compute the `expected` blocks in shared/test-vectors/*.json, so those numbers are
   *derived from the spec* rather than guessed by hand.

This is NOT shipped in any SDK and is not a third supported implementation. It is a
specification oracle. If it disagrees with detection-spec.md, the document wins and this
file is the bug.

Standard library only. Python 3.9+.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

SPEC_VERSION = 1
MODEL_VERSION = "1.0.0"

# --------------------------------------------------------------------------------------
# section 9 — configuration defaults
# --------------------------------------------------------------------------------------

DEFAULT_CONFIG: Dict[str, object] = {
    "minimumGestures": 10,
    "humanThreshold": 0.30,
    "automationThreshold": 0.75,
    "minimumConfidence": 0.60,
    "maxGestureHistory": 100,
    "corroborationSignalMin": 0.70,
    "corroborationRequiredSignals": 2,
    # decisive replay override -- thresholds sit ~6x above the hardest human adversary
    # measured (repeated same-direction feed scrolling reaches dupGestureFraction 0.10)
    "decisiveRepetitionMin": 0.95,
    "decisiveDupGestureMin": 0.60,
    "decisiveMinPairs": 12,
    "decisiveMinGestures": 8,
    "decisiveScoreFloor": 0.90,
    "confidenceFullSampleCount": 30,
    "accessibilitySampleMultiplier": 3,
    "accessibilityConfidenceFactor": 0.60,
    "signalWeights": {
        "timing": 0.28,
        "repetition": 0.28,
        "trajectory": 0.22,
        "coordinate": 0.12,
        "environment": 0.10,
    },
}

SIGNAL_ORDER = ("timing", "repetition", "trajectory", "coordinate", "environment")

AVAILABLE, UNAVAILABLE, UNKNOWN = "AVAILABLE", "UNAVAILABLE", "UNKNOWN"

# --------------------------------------------------------------------------------------
# section 3 — deterministic primitives
# --------------------------------------------------------------------------------------


def clamp01(x: float) -> float:
    """section 3: clamp01(NaN) is explicitly 0, not NaN."""
    if x != x:  # NaN
        return 0.0
    if x < 0.0:
        return 0.0
    if x > 1.0:
        return 1.0
    return x


def mean(v: Sequence[float]) -> float:
    total = 0.0
    for value in v:  # ascending index order, per spec
        total += value
    return total / len(v)


def sd(v: Sequence[float]) -> Optional[float]:
    """Sample standard deviation, n-1 denominator. None when n < 2."""
    n = len(v)
    if n < 2:
        return None
    m = mean(v)
    acc = 0.0
    for value in v:
        d = value - m
        acc += d * d
    return math.sqrt(acc / (n - 1))


def cv(v: Sequence[float]) -> Optional[float]:
    s = sd(v)
    if s is None:
        return None
    m = mean(v)
    if m == 0.0:
        return None
    return s / abs(m)


def log2(x: float) -> float:
    """section 3: ln(x)/ln(2), never a platform log2 intrinsic."""
    return math.log(x) / math.log(2.0)


def normalized_entropy(counts: Sequence[int], n: int, bins: int) -> float:
    denom_arg = min(n, bins)
    if denom_arg <= 1:
        return 0.0
    h = 0.0
    for c in counts:  # ascending bin index
        if c > 0:
            p = c / n
            h += -p * log2(p)
    return h / log2(denom_arg)


def median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def wrap_angle(a: float) -> float:
    """Wrap to (-pi, pi] using round-half-away-from-zero."""
    k = a / (2.0 * math.pi)
    r = math.floor(abs(k) + 0.5) * (1.0 if k >= 0 else -1.0)
    return a - 2.0 * math.pi * r


def weighted_mean(pairs: Sequence[Tuple[float, float]]) -> Optional[float]:
    """pairs of (weight, value) over AVAILABLE terms only; weights renormalized."""
    wsum = 0.0
    acc = 0.0
    for w, value in pairs:
        wsum += w
        acc += w * value
    if wsum <= 0.0:
        return None
    return acc / wsum


def rel_diff(p: float, q: float) -> float:
    return abs(p - q) / max(1e-9, 0.5 * (p + q))


# --------------------------------------------------------------------------------------
# section 2 — input model
# --------------------------------------------------------------------------------------

DOWN, MOVE, UP, CANCEL = "DOWN", "MOVE", "UP", "CANCEL"

TAP, DOUBLE_TAP, LONG_PRESS, SWIPE, DRAG, SCROLL, MULTI_TOUCH, GESTURE_UNKNOWN = (
    "TAP", "DOUBLE_TAP", "LONG_PRESS", "SWIPE", "DRAG", "SCROLL", "MULTI_TOUCH", "UNKNOWN"
)
PATH_TYPES = (SWIPE, DRAG, SCROLL)


@dataclass
class Sample:
    pointerId: int
    phase: str
    t: float
    x: float
    y: float
    pressure: Optional[float] = None
    size: Optional[float] = None
    major: Optional[float] = None
    minor: Optional[float] = None
    toolType: str = "FINGER"
    scroll: bool = False


@dataclass
class Gesture:
    type: str
    path: List[Tuple[float, float]]          # u-space points of the primary pointer
    times: List[float]
    pressures: List[Optional[float]]
    majors: List[Optional[float]]
    t_start: float
    t_end: float
    max_pointers: int
    cancelled: bool = False

    @property
    def duration(self) -> float:
        return self.t_end - self.t_start

    @property
    def path_length(self) -> float:
        total = 0.0
        for i in range(len(self.path) - 1):
            total += _dist(self.path[i], self.path[i + 1])
        return total

    @property
    def straight_distance(self) -> float:
        if len(self.path) < 2:
            return 0.0
        return _dist(self.path[0], self.path[-1])


def _dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    return math.sqrt(dx * dx + dy * dy)


# --------------------------------------------------------------------------------------
# section 2.2 — gesture segmentation
# --------------------------------------------------------------------------------------


def build_gestures(samples: Sequence[Sample], width: int, height: int) -> Tuple[List[Gesture], bool]:
    """Returns (gestures, spatial_ok). spatial_ok is False when the screen size is unusable,
    in which case every spatial feature must report UNAVAILABLE (section 1)."""
    spatial_ok = width > 0 and height > 0
    diag = math.sqrt(float(width) * width + float(height) * height) if spatial_ok else 1.0

    gestures: List[Gesture] = []
    active: Dict[int, None] = {}
    primary: Optional[int] = None
    cur: Optional[Gesture] = None

    for s in samples:
        u = (s.x / diag, s.y / diag) if spatial_ok else (0.0, 0.0)

        if s.phase == DOWN:
            if not active:
                primary = s.pointerId
                cur = Gesture(
                    type=GESTURE_UNKNOWN, path=[], times=[], pressures=[], majors=[],
                    t_start=s.t, t_end=s.t, max_pointers=1,
                )
            active[s.pointerId] = None
            if cur is not None:
                cur.max_pointers = max(cur.max_pointers, len(active))
                if s.pointerId == primary:
                    cur.path.append(u)
                    cur.times.append(s.t)
                    cur.pressures.append(s.pressure)
                    cur.majors.append(s.major)
                if s.scroll:
                    cur.type = SCROLL
            continue

        if cur is None:
            continue  # stray sample with no open gesture

        if s.phase == MOVE:
            if s.pointerId == primary:
                cur.path.append(u)
                cur.times.append(s.t)
                cur.pressures.append(s.pressure)
                cur.majors.append(s.major)
            cur.t_end = s.t
            if s.scroll:
                cur.type = SCROLL
            continue

        # UP or CANCEL
        if s.pointerId == primary:
            cur.path.append(u)
            cur.times.append(s.t)
            cur.pressures.append(s.pressure)
            cur.majors.append(s.major)
        cur.t_end = s.t
        if s.phase == CANCEL:
            cur.cancelled = True
        active.pop(s.pointerId, None)
        if not active:
            prev = gestures[-1] if gestures else None
            cur.type = _classify_gesture(cur, prev, spatial_ok)
            gestures.append(cur)
            cur, primary = None, None

    return gestures, spatial_ok


def _classify_gesture(g: Gesture, prev: Optional[Gesture], spatial_ok: bool) -> str:
    if g.max_pointers > 1:
        return MULTI_TOUCH
    if g.type == SCROLL:
        return SCROLL
    if not spatial_ok:
        # Without a screen size we cannot measure displacement, so we cannot separate a tap
        # from a swipe. Duration is still trustworthy.
        return LONG_PRESS if g.duration > 0.50 else GESTURE_UNKNOWN

    dist = g.straight_distance
    if dist <= 0.02:
        if g.duration > 0.50:
            return LONG_PRESS
        if prev is not None and prev.type == TAP:
            gap = g.t_start - prev.t_end
            centroid_d = _dist(prev.path[0], g.path[0]) if prev.path and g.path else 1.0
            if gap <= 0.30 and centroid_d <= 0.05:
                return DOUBLE_TAP
        return TAP
    return SWIPE if g.duration <= 0.60 else DRAG


# --------------------------------------------------------------------------------------
# section 3.1 / 3.2 — resampling and shape normalization
# --------------------------------------------------------------------------------------

RESAMPLE_N = 32


def resample32(path: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    n = len(path)
    if n < 2:
        p = path[0] if n else (0.0, 0.0)
        return [p] * RESAMPLE_N
    cum = [0.0]
    for i in range(n - 1):
        cum.append(cum[-1] + _dist(path[i], path[i + 1]))
    total = cum[-1]
    if total == 0.0:
        return [path[0]] * RESAMPLE_N

    out: List[Tuple[float, float]] = []
    for k in range(RESAMPLE_N):
        target = total * k / (RESAMPLE_N - 1)
        i = 0
        while i < n - 2 and cum[i + 1] < target:
            i += 1
        seg = cum[i + 1] - cum[i]
        f = 0.0 if seg == 0.0 else (target - cum[i]) / seg
        out.append((path[i][0] + f * (path[i + 1][0] - path[i][0]),
                    path[i][1] + f * (path[i + 1][1] - path[i][1])))
    return out


def shape_normalize(pts: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    cx = mean([p[0] for p in pts])
    cy = mean([p[1] for p in pts])
    acc = 0.0
    for p in pts:
        dx, dy = p[0] - cx, p[1] - cy
        acc += dx * dx + dy * dy
    rms = math.sqrt(acc / len(pts))
    if rms == 0.0:
        return [(0.0, 0.0)] * len(pts)
    return [((p[0] - cx) / rms, (p[1] - cy) / rms) for p in pts]


def mean_point_distance(a: Sequence[Tuple[float, float]], b: Sequence[Tuple[float, float]]) -> float:
    return mean([_dist(a[i], b[i]) for i in range(len(a))])


# --------------------------------------------------------------------------------------
# section 5.1 — timing
# --------------------------------------------------------------------------------------

INTERVAL_CV_REF = 0.35
DURATION_CV_REF = 0.25
INTERVAL_ENTROPY_REF = 0.60
QUANT_GRIDS_MS = (5, 10, 16, 20, 25, 32, 50, 100)
IDLE_GAP_MAX_S = 60.0


def _interval_entropy_bin(v_ms: float) -> int:
    if v_ms < 10.0:
        return 0
    if v_ms >= 10000.0:
        return 15
    idx = int(math.floor(math.log(v_ms / 10.0) / math.log(1000.0) * 16.0))
    return max(0, min(15, idx))


def signal_timing(gestures: Sequence[Gesture]) -> Tuple[Optional[float], str, Dict[str, object]]:
    detail: Dict[str, object] = {}
    if len(gestures) < 4:
        return None, UNKNOWN, detail

    intervals = []
    for j in range(len(gestures) - 1):
        gap = gestures[j + 1].t_start - gestures[j].t_end
        if 0.0 <= gap <= IDLE_GAP_MAX_S:
            intervals.append(gap)
    durations = [g.duration for g in gestures if g.type in (TAP, DOUBLE_TAP)]

    terms: List[Tuple[float, float]] = []

    if len(intervals) >= 3:
        c = cv(intervals)
        if c is not None:
            risk = clamp01(1.0 - c / INTERVAL_CV_REF)
            terms.append((0.20, risk))
            detail["intervalCv"] = c
            detail["intervalCvRisk"] = risk

        ms = [float(round(i * 1000.0)) for i in intervals]
        best_q = -1.0
        for g in QUANT_GRIDS_MS:
            rs = []
            for v in ms:
                m = math.fmod(v, float(g))
                rs.append(min(m, g - m) / g)
            q = 1.0 - 2.0 * mean(rs)
            best_q = max(best_q, q)
        risk = clamp01((best_q - 0.5) / 0.5)
        terms.append((0.30, risk))
        detail["quantization"] = best_q
        detail["quantizationRisk"] = risk

        counts = [0] * 16
        for v in ms:
            counts[_interval_entropy_bin(v)] += 1
        hn = normalized_entropy(counts, len(ms), 16)
        risk = clamp01(1.0 - hn / INTERVAL_ENTROPY_REF)
        terms.append((0.15, risk))
        detail["intervalEntropy"] = hn
        detail["intervalEntropyRisk"] = risk

    if len(durations) >= 3:
        c = cv(durations)
        if c is not None:
            risk = clamp01(1.0 - c / DURATION_CV_REF)
            terms.append((0.35, risk))
            detail["durationCv"] = c
            detail["durationCvRisk"] = risk

    value = weighted_mean(terms)
    if value is None:
        return None, UNKNOWN, detail
    return value, AVAILABLE, detail


# --------------------------------------------------------------------------------------
# section 5.2 — repetition
# --------------------------------------------------------------------------------------

SHAPE_REF = 0.35
POSITION_REF = 0.05
DURATION_REL_REF = 0.30
VELOCITY_REL_REF = 0.30
DUP_SIMILARITY = 0.90
DUP_FRACTION_REF = 0.30
REPETITION_MEAN_FLOOR = 0.55
REPETITION_MEAN_SPAN = 0.35
REPETITION_WINDOW = 20
REPETITION_MIN_PAIRS = 6


def signal_repetition(gestures: Sequence[Gesture], spatial_ok: bool
                      ) -> Tuple[Optional[float], str, Dict[str, object]]:
    detail: Dict[str, object] = {}
    if not spatial_ok:
        return None, UNAVAILABLE, detail

    window = list(gestures[-REPETITION_WINDOW:])
    by_type: Dict[str, List[Gesture]] = {}
    for g in window:
        by_type.setdefault(g.type, []).append(g)

    sims: List[float] = []
    total_gestures = 0
    has_duplicate: List[bool] = []
    for gtype in sorted(by_type):          # deterministic type order
        group = by_type[gtype]
        total_gestures += len(group)
        dup_flags = [False] * len(group)
        is_path = gtype in PATH_TYPES
        shapes = [shape_normalize(resample32(g.path)) for g in group] if is_path else None
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                terms: List[Tuple[float, float]] = []

                if is_path:
                    d_shape = mean_point_distance(shapes[i], shapes[j])
                    terms.append((0.40, clamp01(1.0 - d_shape / SHAPE_REF)))
                    d_pos = 0.5 * (_dist(a.path[0], b.path[0]) + _dist(a.path[-1], b.path[-1]))
                    va = a.path_length / a.duration if a.duration > 0 else 0.0
                    vb = b.path_length / b.duration if b.duration > 0 else 0.0
                    terms.append((0.15, clamp01(1.0 - rel_diff(va, vb) / VELOCITY_REL_REF)))
                else:
                    d_pos = _dist(a.path[0], b.path[0]) if a.path and b.path else 1.0

                terms.append((0.25, clamp01(1.0 - d_pos / POSITION_REF)))
                terms.append((0.20, clamp01(1.0 - rel_diff(a.duration, b.duration) / DURATION_REL_REF)))

                s = weighted_mean(terms)
                if s is not None:
                    sims.append(s)
                    # Duplicate status is only claimed for PATH pairs, where shape had to
                    # agree too. A tap pair offers just two comparable dimensions (position,
                    # duration), so among hundreds of pairs some humans coincidentally match
                    # on both -- calling that a "duplicate" flagged real users who pressed one
                    # button repeatedly. Four agreeing dimensions is evidence; two is chance.
                    if is_path and s >= DUP_SIMILARITY:
                        dup_flags[i] = True
                        dup_flags[j] = True
        has_duplicate.extend(dup_flags)

    if len(sims) < REPETITION_MIN_PAIRS:
        return None, UNKNOWN, detail

    m = mean(sims)
    # Fraction of GESTURES that have at least one near-duplicate partner -- not fraction of
    # pairs. A replay tool cycling a library of 5 recordings produces only ~16% duplicate
    # *pairs* (which dilutes further as the library grows) but 100% duplicated *gestures*.
    dup_gesture_fraction = len([d for d in has_duplicate if d]) / total_gestures
    value = max(clamp01((m - REPETITION_MEAN_FLOOR) / REPETITION_MEAN_SPAN),
                clamp01(dup_gesture_fraction / DUP_FRACTION_REF))
    detail.update({"pairs": len(sims), "meanSimilarity": m,
                   "dupGestureFraction": dup_gesture_fraction})
    return value, AVAILABLE, detail


# --------------------------------------------------------------------------------------
# section 5.3 — trajectory
# --------------------------------------------------------------------------------------

PATH_EFFICIENCY_FLOOR = 0.97
PATH_EFFICIENCY_SPAN = 0.03
VELOCITY_CV_REF = 0.35
PATH_DEVIATION_REF = 0.025
MICRO_TURN_RAD = 0.35
MICRO_COUNT_REF = 3
JERK_CV_REF = 0.60
TRAJ_MIN_SAMPLES = 6
TRAJ_MIN_GESTURES = 3
JERK_MIN_SAMPLES = 8
MICRO_MIN_SAMPLES = 12


def mean_perp_deviation(path: Sequence[Tuple[float, float]]) -> Optional[float]:
    """Mean perpendicular distance from the first->last chord, over resample32(path).

    Sampling-rate invariant, unlike per-segment direction change. See spec section 5.3.
    """
    pts = resample32(path)
    a, b = pts[0], pts[-1]
    chord = _dist(a, b)
    if chord == 0.0:
        return None
    dx, dy = b[0] - a[0], b[1] - a[1]
    total = 0.0
    for p in pts:
        total += abs(dx * (p[1] - a[1]) - dy * (p[0] - a[0])) / chord
    return total / len(pts)


def signal_trajectory(gestures: Sequence[Gesture], spatial_ok: bool
                      ) -> Tuple[Optional[float], str, Dict[str, object]]:
    detail: Dict[str, object] = {}
    if not spatial_ok:
        return None, UNAVAILABLE, detail

    candidates = [g for g in gestures if g.type in PATH_TYPES]
    if len(candidates) < TRAJ_MIN_GESTURES:
        return None, UNKNOWN, detail

    med_samples = median([float(len(g.path)) for g in candidates])
    detail["medianSampleCount"] = med_samples
    if med_samples < TRAJ_MIN_SAMPLES:
        # Sampling too sparse to distinguish a coalesced human swipe from a scripted line.
        return None, UNAVAILABLE, detail

    participating = [g for g in candidates if len(g.path) >= TRAJ_MIN_SAMPLES]
    if len(participating) < TRAJ_MIN_GESTURES:
        return None, UNKNOWN, detail

    per_gesture: List[float] = []
    for g in participating:
        terms: List[Tuple[float, float]] = []
        L = g.path_length
        S = g.straight_distance

        if L > 0.0:
            terms.append((0.30, clamp01((S / L - PATH_EFFICIENCY_FLOOR) / PATH_EFFICIENCY_SPAN)))

        speeds: List[float] = []
        for i in range(len(g.path) - 1):
            dt = g.times[i + 1] - g.times[i]
            if dt > 0.0:
                speeds.append(_dist(g.path[i], g.path[i + 1]) / dt)
        if len(speeds) >= 3:
            c = cv(speeds)
            if c is not None:
                terms.append((0.30, clamp01(1.0 - c / VELOCITY_CV_REF)))

        if len(g.path) >= TRAJ_MIN_SAMPLES and S > 0.0:
            dev = mean_perp_deviation(g.path)
            if dev is not None:
                terms.append((0.20, clamp01(1.0 - (dev / S) / PATH_DEVIATION_REF)))

        if len(g.path) >= MICRO_MIN_SAMPLES:
            angles: List[float] = []
            for i in range(len(g.path) - 1):
                if _dist(g.path[i], g.path[i + 1]) > 0.0:
                    angles.append(math.atan2(g.path[i + 1][1] - g.path[i][1],
                                             g.path[i + 1][0] - g.path[i][0]))
            deltas = [abs(wrap_angle(angles[i + 1] - angles[i])) for i in range(len(angles) - 1)]
            if deltas:
                micro = len([d for d in deltas if d > MICRO_TURN_RAD])
                terms.append((0.10, 1.0 if micro == 0 else clamp01(1.0 - micro / MICRO_COUNT_REF)))

        if len(g.path) >= JERK_MIN_SAMPLES and len(speeds) >= 3:
            accels: List[float] = []
            for i in range(len(speeds) - 1):
                dt = g.times[i + 2] - g.times[i + 1]
                if dt > 0.0:
                    accels.append((speeds[i + 1] - speeds[i]) / dt)
            if len(accels) >= 2:
                c = cv(accels)
                if c is not None:
                    terms.append((0.10, clamp01(1.0 - c / JERK_CV_REF)))

        v = weighted_mean(terms)
        if v is not None:
            per_gesture.append(v)

    if len(per_gesture) < TRAJ_MIN_GESTURES:
        return None, UNKNOWN, detail
    detail["gestures"] = len(per_gesture)
    return median(per_gesture), AVAILABLE, detail


# --------------------------------------------------------------------------------------
# section 5.4 — coordinate
# --------------------------------------------------------------------------------------

EXACT_REPEAT_TOL_DU = 0.0005
EXACT_REPEAT_REF = 0.50
SPATIAL_ENTROPY_REF = 0.70
COORD_MIN_GESTURES = 6
GRID_X, GRID_Y = 16, 32


def signal_coordinate(gestures: Sequence[Gesture], spatial_ok: bool,
                      width: int, height: int) -> Tuple[Optional[float], str, Dict[str, object]]:
    detail: Dict[str, object] = {}
    if not spatial_ok:
        return None, UNAVAILABLE, detail
    pts = [g.path[0] for g in gestures if g.path]
    if len(pts) < COORD_MIN_GESTURES:
        return None, UNKNOWN, detail

    repeats = 0
    for i in range(len(pts)):
        for j in range(i):
            if _dist(pts[i], pts[j]) <= EXACT_REPEAT_TOL_DU:
                repeats += 1
                break
    rate = repeats / len(pts)

    diag = math.sqrt(float(width) * width + float(height) * height)
    counts = [0] * (GRID_X * GRID_Y)
    for (ux, uy) in pts:
        nx = ux * diag / width
        ny = uy * diag / height
        bx = max(0, min(GRID_X - 1, int(math.floor(nx * GRID_X))))
        by = max(0, min(GRID_Y - 1, int(math.floor(ny * GRID_Y))))
        counts[by * GRID_X + bx] += 1
    hn = normalized_entropy(counts, len(pts), GRID_X * GRID_Y)

    value = weighted_mean([
        (0.55, clamp01(rate / EXACT_REPEAT_REF)),
        (0.45, clamp01(1.0 - hn / SPATIAL_ENTROPY_REF)),
    ])
    detail.update({"exactRepeatRate": rate, "spatialEntropy": hn})
    return value, AVAILABLE, detail


# --------------------------------------------------------------------------------------
# section 5.5 — environment (capability-gated)
# --------------------------------------------------------------------------------------

PRESSURE_CV_REF = 0.23
FLAT_FRACTION_REF = 0.50
ENV_WINDOW = 20


def signal_environment(gestures: Sequence[Gesture]) -> Tuple[Optional[float], str, Dict[str, object]]:
    detail: Dict[str, object] = {}

    pressure_capable = False
    area_capable = False
    for g in gestures:
        ps = [p for p in g.pressures if p is not None]
        if len(ps) >= 2:
            s = sd(ps)
            if s is not None and s > 0.0:
                pressure_capable = True
        for m in g.majors:
            if m is not None and m > 0.0:
                area_capable = True
    detail["pressureCapable"] = pressure_capable
    detail["areaCapable"] = area_capable

    if not pressure_capable and not area_capable:
        return None, UNAVAILABLE, detail

    window = list(gestures[-ENV_WINDOW:])
    terms: List[Tuple[float, float]] = []

    if pressure_capable:
        flat, considered, all_p = 0, 0, []
        for g in window:
            ps = [p for p in g.pressures if p is not None]
            all_p.extend(ps)
            if len(ps) >= 3:
                considered += 1
                s = sd(ps)
                if s is not None and s == 0.0:
                    flat += 1
        if considered > 0:
            frac = flat / considered
            terms.append((0.50, clamp01(frac / FLAT_FRACTION_REF)))
            detail["pressureFlatFraction"] = frac
        c = cv(all_p)
        if c is not None:
            terms.append((0.30, clamp01(1.0 - c / PRESSURE_CV_REF)))
            detail["pressureCv"] = c

    if area_capable:
        flat, considered = 0, 0
        for g in window:
            ms = [m for m in g.majors if m is not None]
            if len(ms) >= 3:
                considered += 1
                s = sd(ms)
                if s is not None and s == 0.0:
                    flat += 1
        if considered > 0:
            frac = flat / considered
            terms.append((0.20, clamp01(frac / FLAT_FRACTION_REF)))
            detail["areaFlatFraction"] = frac

    value = weighted_mean(terms)
    if value is None:
        return None, UNAVAILABLE, detail
    return value, AVAILABLE, detail


# --------------------------------------------------------------------------------------
# sections 6, 7, 8 — fusion, confidence, classification
# --------------------------------------------------------------------------------------


@dataclass
class Result:
    classification: str
    reason: str
    automation_score: float
    confidence: float
    raw_score: float
    gesture_count: int
    signals: Dict[str, Tuple[Optional[float], str]] = field(default_factory=dict)
    details: Dict[str, object] = field(default_factory=dict)
    gesture_types: Dict[str, int] = field(default_factory=dict)


def evaluate(samples: Sequence[Sample], width: int, height: int,
             config: Optional[Dict[str, object]] = None,
             accessibility_active: bool = False) -> Result:
    cfg = dict(DEFAULT_CONFIG)
    if config:
        cfg.update(config)
    weights: Dict[str, float] = dict(cfg["signalWeights"])  # type: ignore[arg-type]

    all_gestures, spatial_ok = build_gestures(samples, width, height)
    history = all_gestures[-int(cfg["maxGestureHistory"]):]
    gestures = [g for g in history if not g.cancelled]

    types: Dict[str, int] = {}
    for g in gestures:
        types[g.type] = types.get(g.type, 0) + 1

    t_v, t_a, t_d = signal_timing(gestures)
    r_v, r_a, r_d = signal_repetition(gestures, spatial_ok)
    j_v, j_a, j_d = signal_trajectory(gestures, spatial_ok)
    c_v, c_a, c_d = signal_coordinate(gestures, spatial_ok, width, height)
    e_v, e_a, e_d = signal_environment(gestures)

    signals = {
        "timing": (t_v, t_a), "repetition": (r_v, r_a), "trajectory": (j_v, j_a),
        "coordinate": (c_v, c_a), "environment": (e_v, e_a),
    }
    details = {"timing": t_d, "repetition": r_d, "trajectory": j_d,
               "coordinate": c_d, "environment": e_d}

    available_weight = 0.0
    acc = 0.0
    available_values: List[float] = []
    for name in SIGNAL_ORDER:                      # fixed order, per spec
        value, avail = signals[name]
        if avail == AVAILABLE and value is not None:
            w = weights[name]
            available_weight += w
            acc += w * value
            available_values.append(value)

    gesture_count = len(gestures)
    min_gestures = int(cfg["minimumGestures"])
    if accessibility_active:
        min_gestures *= int(cfg["accessibilitySampleMultiplier"])

    if available_weight <= 0.0:
        reason = "INSUFFICIENT_DATA" if gesture_count < min_gestures else "NO_SIGNALS"
        return Result("UNKNOWN", reason, 0.0, 0.0, 0.0, gesture_count, signals, details, types)

    raw_score = acc / available_weight

    # Corroboration gate (spec section 6.1)
    signal_min = float(cfg["corroborationSignalMin"])
    strong = len([v for v in available_values if v >= signal_min])
    automation_threshold = float(cfg["automationThreshold"])
    if strong >= int(cfg["corroborationRequiredSignals"]):
        automation_score = raw_score
    else:
        automation_score = min(raw_score, automation_threshold - 0.001)

    # Decisive evidence override (spec section 6.2). A weighted mean structurally cannot
    # express "one dimension is conclusive": a replay tool reproduces human-looking
    # trajectories, so timing and trajectory correctly read as innocent and average the
    # conclusive repetition finding down to ~0.47. This override is the single narrow
    # exception, and it is guarded far more tightly than the gate it bypasses.
    rd = details["repetition"]
    decisive = False
    if isinstance(rd, dict) and signals["repetition"][1] == AVAILABLE:
        rep_value = signals["repetition"][0] or 0.0
        if (rep_value >= float(cfg["decisiveRepetitionMin"])
                and float(rd.get("dupGestureFraction", 0.0)) >= float(cfg["decisiveDupGestureMin"])
                and int(rd.get("pairs", 0)) >= int(cfg["decisiveMinPairs"])
                and gesture_count >= int(cfg["decisiveMinGestures"])):
            decisive = True
            automation_score = max(automation_score, float(cfg["decisiveScoreFloor"]))

    automation_score = clamp01(automation_score)
    details["decisiveReplay"] = decisive
    details["strongSignals"] = strong

    c1 = clamp01(gesture_count / float(cfg["confidenceFullSampleCount"]))
    c2 = clamp01(available_weight)
    if len(available_values) < 2:
        c3 = 0.5
    else:
        # Bounded to [0.5, 1.0]: disagreement between signals is a mild caution, not a veto.
        # Corroboration is already enforced structurally by the gate in section 6.1, so
        # penalising dispersion hard here would double-count it and make any session with one
        # dissenting signal permanently unclassifiable.
        s = sd(available_values)
        c3 = 1.0 - 0.5 * clamp01((s or 0.0) / 0.50)
    c4 = clamp01(len(types) / 2.0)

    conf_terms = ((0.40, c1), (0.25, c2), (0.20, c3), (0.15, c4))
    ln_acc = 0.0
    for w, value in conf_terms:
        ln_acc += w * math.log(max(value, 0.01))
    confidence = clamp01(math.exp(ln_acc))
    if accessibility_active:
        confidence = clamp01(confidence * float(cfg["accessibilityConfidenceFactor"]))

    details["confidenceTerms"] = {"sampleSufficiency": c1, "signalCoverage": c2,
                                 "signalAgreement": c3, "gestureDiversity": c4}

    if gesture_count < min_gestures:
        cls, reason = "UNKNOWN", "INSUFFICIENT_DATA"
    elif confidence < float(cfg["minimumConfidence"]):
        cls, reason = "UNKNOWN", "LOW_CONFIDENCE"
    elif automation_score >= automation_threshold:
        cls, reason = "AUTOMATION", "SCORE_AUTOMATION"
    elif automation_score <= float(cfg["humanThreshold"]):
        cls, reason = "HUMAN", "SCORE_HUMAN"
    else:
        cls, reason = "UNKNOWN", "INDETERMINATE"

    return Result(cls, reason, automation_score, confidence, raw_score,
                  gesture_count, signals, details, types)
