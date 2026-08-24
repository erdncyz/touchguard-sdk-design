"""Diagnostic run of every scenario through the reference engine.

Not a test — a calibration workbench. Prints each scenario's signals so the constants in
detection-spec.md can be sanity-checked before two native ports are written against them.

Usage:  python3 probe.py
"""

from __future__ import annotations

import scenarios as sc
from reference_engine import Sample, evaluate

CASES = [
    ("human-mixed",            sc.human_mixed(),                        1440, 3120, False),
    ("human-taps-34",          sc.human_taps_only(11, 34),              1440, 3120, False),
    ("human-swipes-20",        sc.human_swipes_only(12, 20),            1440, 3120, False),
    ("human-taps-5 (thin)",    sc.human_taps_only(13, 5),               1440, 3120, False),
    ("bot-fixed-taps",         sc.bot_fixed_taps(),                     1440, 3120, False),
    ("bot-jittered-taps",      sc.bot_jittered_taps(),                  1440, 3120, False),
    ("bot-appium-taps",        sc.bot_appium_taps(),                    1440, 3120, False),
    ("bot-linear-swipes",      sc.bot_linear_swipes(),                  1440, 3120, False),
    ("bot-record-replay",      sc.bot_record_replay(),                  1440, 3120, False),
    ("fp-fast-human-tapper",   sc.fast_human_tapper(),                  1440, 3120, False),
    ("fp-same-button-32x",     sc.same_button_taps(),                   1440, 3120, False),
    ("fp-metronomic-human",    sc.metronomic_human(),                   1440, 3120, False),
    ("fp-accessibility-user",  sc.accessibility_user(),                 1440, 3120, True),
    ("fp-game-player",         sc.human_swipes_only(14, 30, flick=True),1440, 3120, False),
    ("fp-repeated-scrolling",  sc.repeated_scrolling(),                 1440, 3120, False),
    ("fp-no-pressure-device",  sc.human_mixed(seed=777),                1440, 3120, False),
    ("fp-quantized-area",      sc.quantized_area_device(),               1440, 3120, False),
    ("fp-single-area-bucket",  sc.single_area_bucket_device(),           1440, 3120, False),
    ("fp-sparse-sampling",     sc.human_swipes_only(15, 20, n_samples=3),1440, 3120, False),
    ("availability-no-screen", sc.human_mixed(seed=99),                    0,    0, False),
    ("boundary-2-taps",        sc.human_taps_only(16, 2),               1440, 3120, False),
    ("boundary-3-taps",        sc.human_taps_only(17, 3),               1440, 3120, False),
    ("boundary-4-taps",        sc.human_taps_only(18, 4),               1440, 3120, False),
    ("cancelled-gestures",     sc.cancelled_gestures(),                 1440, 3120, False),
]

_idx = [i for i, c in enumerate(CASES) if c[0] == "fp-no-pressure-device"][0]
CASES[_idx] = ("fp-no-pressure-device",
               [Sample(s.pointerId, s.phase, s.t, s.x, s.y, None, None, None, None,
                       s.toolType, s.scroll) for s in sc.human_mixed(seed=777)],
               1440, 3120, False)

def fmt(v, a):
    return f"{'--   ' if v is None else f'{v:.3f}'}/{a[:2]}"

print(f"{'scenario':<24} {'class':<11} {'score':>6} {'conf':>6} {'n':>3}  "
      f"{'timing':>9} {'repet':>9} {'traject':>9} {'coord':>9} {'env':>9}")
print("-" * 116)
for name, samples, w, h, access in CASES:
    r = evaluate(samples, w, h, accessibility_active=access)
    s = r.signals
    rd = r.details.get("repetition") or {}
    dup = rd.get("dupGestureFraction")
    msim = rd.get("meanSimilarity")
    extra = ("" if dup is None
             else f"  [pairs={rd.get('pairs')} meanSim={msim:.3f} dupGest={dup:.3f}]")
    td = r.details.get("timing") or {}
    if td.get("durationCv") is not None:
        extra += f" [durCv={td['durationCv']:.4f} n={int(td.get('durationCount', 0))}]"
    fired = [k for k in ("decisiveReplay", "decisiveFixedHold") if r.details.get(k)]
    if fired:
        extra += "  OVERRIDE:" + ",".join(fired)
    print(f"{name:<24} {r.classification:<11} {r.automation_score:>6.3f} {r.confidence:>6.3f} "
          f"{r.gesture_count:>3}  "
          f"{fmt(*s['timing']):>9} {fmt(*s['repetition']):>9} {fmt(*s['trajectory']):>9} "
          f"{fmt(*s['coordinate']):>9} {fmt(*s['environment']):>9}   {r.reason}{extra}")
