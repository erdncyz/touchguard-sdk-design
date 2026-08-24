"""
Synthetic touch-stream generators for TouchGuard test vectors.

Determinism is a hard requirement: the same seed must produce byte-identical vectors on any
machine, forever, or the Kotlin and Swift suites would drift apart. So this module uses its own
LCG rather than `random` (whose stream is a CPython implementation detail) and never touches
wall-clock time.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional, Tuple

from reference_engine import CANCEL, DOWN, MOVE, UP, Sample

W, H = 1440, 3120

class Rng:
    """Numerical Recipes LCG. Fully specified, portable, reproducible."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next_u32(self) -> int:
        self.state = (1664525 * self.state + 1013904223) & 0xFFFFFFFF
        return self.state

    def uniform(self) -> float:
        return self.next_u32() / 4294967296.0

    def between(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.uniform()

    def sign(self) -> float:
        return 1.0 if self.uniform() < 0.5 else -1.0

def _round6(v: float) -> float:
    """Vectors are JSON; pin decimals so both ports parse identical doubles."""
    return round(v, 6)

def human_tap(rng: Rng, t0: float, cx: Optional[float] = None, cy: Optional[float] = None,
              with_pressure: bool = True) -> Tuple[List[Sample], float]:
    """A human tap: a short press with a little positional drift and varying pressure."""
    x = rng.between(120, W - 120) if cx is None else cx
    y = rng.between(300, H - 300) if cy is None else cy
    duration = rng.between(0.065, 0.175)
    n_move = 1 + int(rng.uniform() * 3)

    out: List[Sample] = []

    def press(u: float) -> Optional[float]:
        if not with_pressure:
            return None

        return _round6(0.28 + 0.34 * math.sin(math.pi * u) + rng.between(-0.04, 0.04))

    out.append(Sample(0, DOWN, _round6(t0), _round6(x), _round6(y), press(0.05),
                      major=_round6(rng.between(9.0, 13.0)) if with_pressure else None))
    for i in range(n_move):
        u = (i + 1) / (n_move + 1)
        out.append(Sample(0, MOVE, _round6(t0 + duration * u),
                          _round6(x + rng.between(-2.5, 2.5)),
                          _round6(y + rng.between(-2.5, 2.5)), press(u),
                          major=_round6(rng.between(9.0, 14.0)) if with_pressure else None))
    out.append(Sample(0, UP, _round6(t0 + duration),
                      _round6(x + rng.between(-3.0, 3.0)),
                      _round6(y + rng.between(-3.0, 3.0)), press(0.95),
                      major=_round6(rng.between(8.0, 12.0)) if with_pressure else None))
    return out, t0 + duration

def human_swipe(rng: Rng, t0: float, n_samples: Optional[int] = None,
                with_pressure: bool = True, flick: bool = False) -> Tuple[List[Sample], float]:
    """A human swipe: bowed path, ease-in-out speed profile, positional jitter."""
    x0 = rng.between(200, W - 200)
    y0 = rng.between(500, H - 500)
    angle = rng.between(0.0, 2.0 * math.pi)
    length = rng.between(400, 1100)
    x1 = x0 + math.cos(angle) * length
    y1 = y0 + math.sin(angle) * length

    x1 = min(max(x1, 40.0), W - 40.0)
    y1 = min(max(y1, 40.0), H - 40.0)

    duration = rng.between(0.08, 0.22) if flick else rng.between(0.16, 0.46)
    n = n_samples if n_samples is not None else (14 + int(rng.uniform() * 11))

    chord = math.hypot(x1 - x0, y1 - y0)

    px, py = -(y1 - y0) / chord, (x1 - x0) / chord
    bow = chord * rng.between(0.05, 0.11) * rng.sign()

    out: List[Sample] = []
    for i in range(n):
        lin = i / (n - 1)

        prog = lin * lin * (3.0 - 2.0 * lin)
        prog = min(1.0, max(0.0, prog + rng.between(-0.02, 0.02) * (0.0 if i in (0, n - 1) else 1.0)))
        bx = x0 + (x1 - x0) * prog
        by = y0 + (y1 - y0) * prog

        off = bow * math.sin(math.pi * prog)
        jx = rng.between(-0.006, 0.006) * chord
        jy = rng.between(-0.006, 0.006) * chord
        x = bx + px * off + jx
        y = by + py * off + jy
        t = t0 + duration * lin
        phase = DOWN if i == 0 else (UP if i == n - 1 else MOVE)
        pressure = (_round6(0.30 + 0.30 * math.sin(math.pi * prog) + rng.between(-0.05, 0.05))
                    if with_pressure else None)
        major = _round6(rng.between(9.0, 15.0)) if with_pressure else None
        out.append(Sample(0, phase, _round6(t), _round6(x), _round6(y), pressure, major=major))
    return out, t0 + duration

def bot_tap(t0: float, x: float, y: float, duration: float = 0.05,
            pressure: Optional[float] = 1.0, major: Optional[float] = 0.0,
            n_move: int = 1) -> Tuple[List[Sample], float]:
    """Injected tap: identical coordinates, fixed duration, flat pressure, zero contact area.

    This is what `adb shell input tap` / UIAutomator / XCUITest produce.
    """
    out = [Sample(0, DOWN, _round6(t0), x, y, pressure, major=major)]
    for i in range(n_move):
        u = (i + 1) / (n_move + 1)
        out.append(Sample(0, MOVE, _round6(t0 + duration * u), x, y, pressure, major=major))
    out.append(Sample(0, UP, _round6(t0 + duration), x, y, pressure, major=major))
    return out, t0 + duration

def bot_linear_swipe(t0: float, x0: float, y0: float, x1: float, y1: float,
                     duration: float = 0.30, n: int = 20,
                     pressure: Optional[float] = 1.0,
                     major: Optional[float] = 0.0) -> Tuple[List[Sample], float]:
    """Injected swipe: perfect line, constant velocity, flat pressure."""
    out: List[Sample] = []
    for i in range(n):
        u = i / (n - 1)
        phase = DOWN if i == 0 else (UP if i == n - 1 else MOVE)
        out.append(Sample(0, phase, _round6(t0 + duration * u),
                          _round6(x0 + (x1 - x0) * u), _round6(y0 + (y1 - y0) * u),
                          pressure, major=major))
    return out, t0 + duration

def replay(samples: List[Sample], t_offset: float,
           jitter_px: float = 0.0, rng: Optional[Rng] = None) -> List[Sample]:
    """Replay a recorded gesture at a new time, optionally with sub-pixel-ish jitter.

    Models a record/replay tool: the *shape* and timing are reproduced exactly, which is
    precisely what the repetition signal exists to catch.
    """
    base = samples[0].t
    out: List[Sample] = []
    for s in samples:
        dx = dy = 0.0
        if jitter_px > 0.0 and rng is not None:
            dx = rng.between(-jitter_px, jitter_px)
            dy = rng.between(-jitter_px, jitter_px)
        out.append(Sample(s.pointerId, s.phase, _round6(t_offset + (s.t - base)),
                          _round6(s.x + dx), _round6(s.y + dy),
                          s.pressure, s.size, s.major, s.minor, s.toolType, s.scroll))
    return out

Scenario = Tuple[str, str, str, int, int, List[Sample], Dict[str, object]]

def _seq(builders: List[Callable[[float], Tuple[List[Sample], float]]],
         gaps: List[float], t0: float = 1.0) -> List[Sample]:
    out: List[Sample] = []
    t = t0
    for i, build in enumerate(builders):
        samples, t_end = build(t)
        out.extend(samples)
        t = t_end + gaps[i]
    return out

def human_mixed(seed: int = 20260821, taps: int = 20, swipes: int = 14) -> List[Sample]:
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    order = [True] * taps + [False] * swipes

    for i in range(len(order)):
        j = (i * 7) % len(order)
        order[i], order[j] = order[j], order[i]
    for is_tap in order:
        if is_tap:
            samples, t = human_tap(rng, t)
        else:
            samples, t = human_swipe(rng, t)
        out.extend(samples)
        t += rng.between(0.18, 1.30)
    return out

def human_taps_only(seed: int, n: int, with_pressure: bool = True) -> List[Sample]:
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        samples, t = human_tap(rng, t, with_pressure=with_pressure)
        out.extend(samples)
        t += rng.between(0.20, 1.20)
    return out

def human_swipes_only(seed: int, n: int, n_samples: Optional[int] = None,
                      with_pressure: bool = True, flick: bool = False) -> List[Sample]:
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        samples, t = human_swipe(rng, t, n_samples=n_samples,
                                 with_pressure=with_pressure, flick=flick)
        out.extend(samples)
        t += rng.between(0.12, 0.70)
    return out

def bot_fixed_taps(n: int = 24, interval: float = 0.10) -> List[Sample]:
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        samples, t = bot_tap(t, 720.0, 1560.0, duration=0.05)
        out.extend(samples)
        t += interval
    return out

def bot_appium_taps(seed: int = 41, n: int = 12) -> List[Sample]:
    """An Appium / XCUITest suite driving a real app, modelled from a field capture.

    The hardest tap-only automation case, and the one every graded signal gets wrong:

    - Taps land on *different* UI targets, so `repetition` can never exceed its 0.55 offset
      (tap pairs compare on position and duration only) and honestly reports 0.0 -- with 0.28 of
      weight voting "human".
    - Intervals are WebDriver round-trip latency, which is genuinely irregular: `intervalCv`,
      `intervalQuantization` and `intervalEntropy` all read innocent. The script pays nothing
      for this; the network gives it away for free.
    - There are no path gestures, so `trajectory` is UNKNOWN.
    - iOS reports no force on a device without 3D Touch and only two samples per tap, so
      `environment` is UNAVAILABLE: `pressureCapable` is false, and `areaFlat` needs three
      `major` samples in one gesture.

    What is left is the one quantity the framework does not expose: the finger-down duration,
    which is identical to the microsecond. Only the section 6.3 override can act on that.
    """
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    hold = 0.1
    for i in range(n):
        # Scripted element coordinates: a walk over distinct controls, not one hot spot.
        x = 160.0 + float((i * 173) % 1120)
        y = 420.0 + float((i * 397) % 2280)
        out.append(Sample(0, DOWN, _round6(t), x, y, None, major=5.0))
        out.append(Sample(0, UP, _round6(t + hold), x, y, None, major=5.0))
        t += hold + rng.between(1.2, 5.5)
    return out

def bot_jittered_taps(seed: int = 7, n: int = 24) -> List[Sample]:
    """A 'human-like randomized' bot: coordinates and sleeps jittered, but the sleeps are
    still drawn from a 100 ms grid and the press duration is untouched."""
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        x = 720.0 + rng.between(-14.0, 14.0)
        y = 1560.0 + rng.between(-14.0, 14.0)
        samples, t = bot_tap(t, _round6(x), _round6(y), duration=0.06)
        out.extend(samples)
        t += 0.1 * (1 + int(rng.uniform() * 5))
    return out

def bot_linear_swipes(n: int = 14) -> List[Sample]:
    out: List[Sample] = []
    t = 1.0
    for i in range(n):
        y = 2200.0 - (i % 3) * 40.0
        samples, t = bot_linear_swipe(t, 720.0, y, 720.0, y - 1200.0, duration=0.30, n=20)
        out.extend(samples)
        t += 0.40
    return out

def bot_record_replay(seed: int = 99) -> List[Sample]:
    """Five genuinely human-recorded gestures, each replayed four times.

    Timing and coordinates are jittered a little, so timing alone is weak; the trajectories
    are near-identical, so repetition must carry the detection.
    """
    rng = Rng(seed)
    recorded: List[List[Sample]] = []
    t = 1.0
    for _ in range(5):
        samples, t = human_swipe(rng, t)
        recorded.append(samples)
        t += 0.4

    out: List[Sample] = []
    t = 1.0
    for rep in range(4):
        for samples in recorded:
            block = replay(samples, t, jitter_px=1.5, rng=rng)
            out.extend(block)
            t = block[-1].t + rng.between(0.25, 0.55)
    return out

def accessibility_user(seed: int = 4242, n: int = 34) -> List[Sample]:
    """TalkBack / Switch Control style: synthesized taps at exact element centres, uniform
    durations, no pressure variation. Behaviorally indistinguishable from a script."""
    rng = Rng(seed)
    elements = [(240.0, 600.0), (720.0, 900.0), (1200.0, 900.0),
                (720.0, 1500.0), (720.0, 2100.0), (400.0, 2700.0)]
    out: List[Sample] = []
    t = 1.0
    for i in range(n):
        ex, ey = elements[i % len(elements)]
        samples, t = bot_tap(t, ex, ey, duration=0.08, pressure=1.0, major=0.0)
        out.extend(samples)
        t += rng.between(0.6, 2.4)
    return out

def same_button_taps(seed: int = 1234, n: int = 32) -> List[Sample]:
    """A real human pressing one button 32 times: same target, human variability."""
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        samples, t = human_tap(rng, t,
                               cx=_round6(720.0 + rng.between(-22.0, 22.0)),
                               cy=_round6(2400.0 + rng.between(-16.0, 16.0)))
        out.extend(samples)
        t += rng.between(0.22, 0.95)
    return out

def fast_human_tapper(seed: int = 555, n: int = 34) -> List[Sample]:
    """An impatient human tapping fast and rhythmically — the classic auto-clicker lookalike."""
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        x = 720.0 + rng.between(-30.0, 30.0)
        y = 2000.0 + rng.between(-24.0, 24.0)
        samples, t = human_tap(rng, t, cx=_round6(x), cy=_round6(y))
        out.extend(samples)
        t += rng.between(0.10, 0.26)
    return out

def metronomic_human(seed: int = 808, n: int = 34) -> List[Sample]:
    """A human at a near-steady tempo (music app, drum pad): timing risk saturates alone."""
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        samples, t = human_tap(rng, t)
        out.extend(samples)
        t += 0.50 + rng.between(-0.012, 0.012)
    return out

def repeated_scrolling(seed: int = 2468, n: int = 22) -> List[Sample]:
    """A human scrolling a feed: same direction, similar length, over and over.

    This is the hardest real-world adversary for the repetition signal -- the most common
    human behavior there is, and superficially the most replay-like. If the replay detector
    fires here, it fires on everyone.
    """
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for _ in range(n):
        x0 = 720.0 + rng.between(-90.0, 90.0)
        y0 = 2300.0 + rng.between(-160.0, 160.0)
        length = rng.between(900.0, 1250.0)
        duration = rng.between(0.18, 0.34)
        n_s = 16 + int(rng.uniform() * 8)
        chord = length
        bow = chord * rng.between(0.03, 0.08) * rng.sign()
        for i in range(n_s):
            lin = i / (n_s - 1)
            prog = lin * lin * (3.0 - 2.0 * lin)
            if i not in (0, n_s - 1):
                prog = min(1.0, max(0.0, prog + rng.between(-0.025, 0.025)))
            y = y0 - length * prog
            x = x0 + bow * math.sin(math.pi * prog) + rng.between(-0.008, 0.008) * chord
            phase = DOWN if i == 0 else (UP if i == n_s - 1 else MOVE)
            out.append(Sample(0, phase, _round6(t + duration * lin), _round6(x), _round6(y),
                              _round6(0.30 + 0.28 * math.sin(math.pi * prog)
                                      + rng.between(-0.05, 0.05)),
                              major=_round6(rng.between(9.0, 15.0))))
        t += duration + rng.between(0.25, 1.10)
    return out

AREA_STEP = 12.104

def _requantize_area(samples: List[Sample], buckets: int) -> List[Sample]:
    """Re-report every contact radius on a coarse grid, the way real hardware does.

    Measured on an iPhone 15 Pro Max: `UITouch.majorRadius` for a real finger only ever took the
    values 12.104 and 24.208 -- multiples of one step, with `majorRadiusTolerance` 6.052, exactly
    half of it. A genuine swipe therefore holds one value for its whole duration, which is why
    `areaFlat` needs the `areaResolved` gate (spec 5.5). `buckets == 1` is the harsher hardware
    that reports a single radius for every touch there is.
    """
    out: List[Sample] = []
    gesture = -1
    for s in samples:
        if s.phase == DOWN:
            gesture += 1
        if s.major is None:
            out.append(s)
            continue
        # The bucket is fixed for the whole gesture -- that is the part that matters. Two of every
        # three gestures land on the lower step, which reproduces the measured area CV of 0.354.
        step = 1 if buckets == 1 else 1 + (0 if gesture % 3 else 1) % buckets
        out.append(Sample(s.pointerId, s.phase, s.t, s.x, s.y, s.pressure, s.size,
                          _round6(step * AREA_STEP), s.minor, s.toolType, s.scroll))
    return out

def _strip_force(samples: List[Sample]) -> List[Sample]:
    """No force sensor: `pressure` is absent, exactly as `maximumPossibleForce == 0` reports."""
    return [Sample(s.pointerId, s.phase, s.t, s.x, s.y, None, None, s.major, s.minor,
                   s.toolType, s.scroll) for s in samples]

def quantized_area_device(seed: int = 606, buckets: int = 2) -> List[Sample]:
    """A human on the measured hardware: no force sensor, contact area on a coarse grid.

    Both halves matter. Without force, the area terms are the *only* terms, so nothing dilutes
    them -- which is how an unguarded `areaFlat` reached 1.0 for a real hand on the measured
    iPhone and pointed the whole 0.10 of `environment` at the user.
    """
    return _requantize_area(_strip_force(human_mixed(seed=seed)), buckets)

def single_area_bucket_device(seed: int = 707) -> List[Sample]:
    """A human on hardware with one area bucket and no force sensing.

    Every genuine touch reports the same radius, so `areaCv` reads exactly 1.0 -- the same
    reading injected input produces. The two are indistinguishable from area alone, which is
    why spec 5.5 caps `environment` at 0.60 when `areaCv` stands by itself.
    """
    return _requantize_area(_strip_force(human_mixed(seed=seed)), buckets=1)

def cancelled_gestures(seed: int = 31337, n: int = 12) -> List[Sample]:
    """Gestures torn down by CANCEL (scroll takeover, phone call). Must be excluded."""
    rng = Rng(seed)
    out: List[Sample] = []
    t = 1.0
    for i in range(n):
        samples, t = human_tap(rng, t)
        if i % 2 == 0:
            samples[-1] = Sample(samples[-1].pointerId, CANCEL, samples[-1].t,
                                 samples[-1].x, samples[-1].y, samples[-1].pressure,
                                 major=samples[-1].major)
        out.extend(samples)
        t += rng.between(0.2, 0.9)
    return out
