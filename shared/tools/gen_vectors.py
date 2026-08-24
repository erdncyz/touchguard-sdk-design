"""
Generate shared/test-vectors/*.json from the scenarios and the reference engine.

The `expected` block of every vector is *computed from the specification*, never hand-written.
That is the point: the Kotlin and Swift suites then assert against numbers that came out of an
independent transcription of detection-spec.md rather than out of somebody's estimate.

Usage:  python3 gen_vectors.py            # writes ../test-vectors/
        python3 gen_vectors.py --check    # verify on-disk vectors still match (CI use)
"""

from __future__ import annotations

import json
import os
import sys
from typing import Dict, List, Optional, Tuple

import scenarios as sc
from reference_engine import AVAILABLE, SIGNAL_ORDER, Sample, evaluate

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "test-vectors")

W, H = 1440, 3120

def _strip_pressure(samples: List[Sample]) -> List[Sample]:
    return [Sample(s.pointerId, s.phase, s.t, s.x, s.y, None, None, None, None,
                   s.toolType, s.scroll) for s in samples]

VECTORS: List[Tuple[str, str, str, int, int, List[Sample], Dict[str, bool]]] = [
    ("human-mixed-taps-swipes", "human",
     "34 human gestures interleaving taps and swipes: varied intervals, bowed paths, "
     "ease-in-out velocity, varying pressure. The canonical HUMAN case.",
     W, H, sc.human_mixed(), {}),

    ("human-taps-only", "human",
     "34 human taps spread across the screen. Trajectory is UNKNOWN (no path gestures) and "
     "must renormalize away rather than count against the user.",
     W, H, sc.human_taps_only(11, 34), {}),

    ("human-swipes-only", "human",
     "20 human swipes in varied directions.",
     W, H, sc.human_swipes_only(12, 20), {}),

    ("human-thin-sample", "boundary",
     "5 human taps: past minimumGestures (3) but short of confidenceFullSampleCount (8). "
     "Exercises the confidence ramp.",
     W, H, sc.human_taps_only(13, 5), {}),

    ("bot-fixed-taps", "automation",
     "Auto clicker / `adb shell input tap`: identical coordinates, fixed 50 ms press, fixed "
     "100 ms interval, flat pressure, zero contact area. Timing, repetition and coordinate "
     "all saturate.",
     W, H, sc.bot_fixed_taps(), {}),

    ("bot-jittered-taps", "automation",
     "Human-like randomized automation: coordinates and sleeps jittered, but sleeps are drawn "
     "from a 100 ms grid and press duration is constant. Was a known miss at 0.730 until the "
     "section 6.3 fixed-hold override; the constant press duration is what now carries it.",
     W, H, sc.bot_jittered_taps(), {}),

    ("bot-appium-taps", "automation",
     "Appium/XCUITest driving a real app, modelled from a field capture: taps on distinct UI "
     "targets, so repetition is structurally 0.0; WebDriver latency makes the intervals "
     "genuinely irregular; no path gestures, so trajectory is UNKNOWN; no force and two samples "
     "per tap, so environment is UNAVAILABLE. Every graded signal reads human. Detection rests "
     "entirely on the section 6.3 fixed-hold override.",
     W, H, sc.bot_appium_taps(), {}),

    ("bot-linear-swipes", "automation",
     "Scripted linear drags: perfect straight lines at constant velocity.",
     W, H, sc.bot_linear_swipes(), {}),

    ("bot-record-replay", "automation",
     "Record/replay tooling: five genuinely human-recorded swipes, each replayed four times "
     "with small jitter. Timing and trajectory correctly read as human; detection rests "
     "entirely on the decisive replay override in spec section 6.2.",
     W, H, sc.bot_record_replay(), {}),

    ("fp-fast-human-tapper", "false-positive-guard",
     "An impatient human tapping fast and rhythmically in a small area -- the classic "
     "auto-clicker lookalike.",
     W, H, sc.fast_human_tapper(), {}),

    ("fp-same-button-32x", "false-positive-guard",
     "A real human pressing one button 32 times. Position similarity is ~1.0 across every "
     "pair; only human duration variance separates it from a clicker.",
     W, H, sc.same_button_taps(), {}),

    ("fp-metronomic-human", "false-positive-guard",
     "A human at a near-steady tempo (drum pad, music app). The timing signal saturates to "
     "~0.58 on its own; the corroboration gate must hold.",
     W, H, sc.metronomic_human(), {}),

    ("fp-repeated-scrolling", "false-positive-guard",
     "A human scrolling a feed: same direction, similar length, 22 times. The hardest "
     "real-world adversary for the replay override, and the vector that calibrates its "
     "dupGestureFraction threshold.",
     W, H, sc.repeated_scrolling(), {}),

    ("fp-accessibility-user", "false-positive-guard",
     "Assistive-service-synthesized taps at exact element centres with uniform durations, "
     "with accessibilityActive set. Genuinely indistinguishable from a script, so UNKNOWN is "
     "the honest answer -- but never AUTOMATION.",
     W, H, sc.accessibility_user(), {"accessibilityActive": True}),

    ("fp-game-player", "false-positive-guard",
     "30 rapid human flicks. High path efficiency is intrinsic to a flick.",
     W, H, sc.human_swipes_only(14, 30, flick=True), {}),

    ("fp-no-pressure-device", "false-positive-guard",
     "Human gestures on a device that reports no pressure and no contact area. The "
     "environment signal must become UNAVAILABLE and renormalize away (spec section 4).",
     W, H, _strip_pressure(sc.human_mixed(seed=777)), {}),

    ("fp-quantized-area-device", "false-positive-guard",
     "Human gestures on hardware that reports contact area on a coarse grid -- modelled from an "
     "iPhone 15 Pro Max, where a real finger only ever produced the radii 12.104 and 24.208. A "
     "genuine swipe holds one value for its whole duration, so an unguarded areaFlat reads 1.0 "
     "and puts the whole environment weight behind accusing the user. The areaResolved gate in "
     "spec section 5.5 is what this vector pins.",
     W, H, sc.quantized_area_device(), {}),

    ("fp-single-area-bucket-device", "false-positive-guard",
     "Human gestures on hardware with one area bucket and no force sensing: every touch reports "
     "the same radius, so areaCv reads exactly 1.0 -- identical to injected input, and "
     "indistinguishable from it by area alone. Pins the 0.60 cap that keeps areaCv from ever "
     "casting a strong-signal vote (spec section 5.5).",
     W, H, sc.single_area_bucket_device(), {}),

    ("fp-sparse-sampling", "false-positive-guard",
     "Human swipes delivered as only 3 samples each, as happens when Android coalesces MOVE "
     "events under load. Trajectory features must become UNAVAILABLE rather than reading the "
     "sparse path as a scripted line.",
     W, H, sc.human_swipes_only(15, 20, n_samples=3), {}),

    ("availability-no-screen-size", "availability",
     "Screen size unavailable. Every spatial signal must be UNAVAILABLE; timing survives.",
     0, 0, sc.human_mixed(seed=99), {}),

    ("availability-insufficient-gestures", "boundary",
     "2 human taps, below minimumGestures (3). Must be UNKNOWN/INSUFFICIENT_DATA.",
     W, H, sc.human_taps_only(16, 2), {}),

    ("boundary-three-gestures", "boundary",
     "3 human taps: at minimumGestures, but no behavioral signal has enough input yet, so only "
     "environment is AVAILABLE. The confidence floor -- not the gesture count -- must withhold "
     "the verdict: UNKNOWN/LOW_CONFIDENCE.",
     W, H, sc.human_taps_only(17, 3), {}),

    ("boundary-earliest-verdict", "boundary",
     "4 human taps: the earliest gestureCount at which timing and repetition can be AVAILABLE, "
     "and therefore the first report the engine is allowed to classify. Must be HUMAN.",
     W, H, sc.human_taps_only(18, 4), {}),

    ("availability-cancelled-gestures", "availability",
     "12 gestures, every other one terminated by CANCEL. Cancelled gestures must be excluded "
     "from gestureCount and from every feature, leaving 6 usable.",
     W, H, sc.cancelled_gestures(), {}),
]

def sample_to_json(s: Sample) -> Dict[str, object]:
    out: Dict[str, object] = {"pointerId": s.pointerId, "phase": s.phase,
                              "t": s.t, "x": s.x, "y": s.y}
    if s.pressure is not None:
        out["pressure"] = s.pressure
    if s.size is not None:
        out["size"] = s.size
    if s.major is not None:
        out["major"] = s.major
    if s.minor is not None:
        out["minor"] = s.minor
    if s.toolType != "FINGER":
        out["toolType"] = s.toolType
    if s.scroll:
        out["scroll"] = True
    return out

def r3(v: float) -> float:
    return round(v, 3)

def build_vector(name: str, category: str, description: str, w: int, h: int,
                 samples: List[Sample], flags: Dict[str, bool]) -> Dict[str, object]:
    access = bool(flags.get("accessibilityActive", False))
    r = evaluate(samples, w, h, accessibility_active=access)

    guard = category == "false-positive-guard"

    signals: Dict[str, object] = {}
    for sig in SIGNAL_ORDER:
        value, avail = r.signals[sig]
        entry: Dict[str, object] = {"availability": avail}
        if avail == AVAILABLE and value is not None:
            if guard:

                entry["value"] = {"min": 0.0, "max": r3(min(1.0, value + 0.15))}
            else:
                entry["value"] = r3(value)
        signals[sig] = entry

    expected: Dict[str, object] = {
        "classification": r.classification,
        "classificationReason": r.reason,
        "gestureCount": r.gesture_count,
        "gestureTypes": dict(sorted(r.gesture_types.items())),
        "signals": signals,
    }
    if guard:
        expected["notAutomation"] = True
        expected["automationScore"] = {"min": 0.0, "max": r3(min(1.0, r.automation_score + 0.15))}
        expected["confidence"] = {"min": 0.0, "max": 1.0}
    else:
        expected["automationScore"] = r3(r.automation_score)
        expected["confidence"] = r3(r.confidence)

    vector: Dict[str, object] = {
        "name": name,
        "specVersion": 1,
        "description": description,
        "category": category,
        "screen": {"width": w, "height": h},
        "tolerance": 0.001,
    }
    if flags:
        vector["flags"] = flags
    vector["samples"] = [sample_to_json(s) for s in samples]
    vector["expected"] = expected
    return vector

def main() -> int:
    check = "--check" in sys.argv
    out_dir = os.path.normpath(OUT_DIR)
    os.makedirs(out_dir, exist_ok=True)

    failures = 0
    index: List[Dict[str, object]] = []
    for name, category, description, w, h, samples, flags in VECTORS:
        vector = build_vector(name, category, description, w, h, samples, flags)
        path = os.path.join(out_dir, name + ".json")
        text = json.dumps(vector, indent=2, sort_keys=False) + "\n"

        if check:
            if not os.path.exists(path):
                print(f"MISSING  {name}")
                failures += 1
            else:
                with open(path, "r", encoding="utf-8") as fh:
                    if fh.read() != text:
                        print(f"STALE    {name}")
                        failures += 1
        else:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)

        exp = vector["expected"]
        index.append({
            "name": name,
            "category": category,
            "classification": exp["classification"],
            "gestureCount": exp["gestureCount"],
            "sampleCount": len(vector["samples"]),
        })
        print(f"{'check' if check else 'write'}  {name:<36} "
              f"{exp['classification']:<11} n={exp['gestureCount']:<3} "
              f"samples={len(vector['samples'])}")

    index_path = os.path.join(out_dir, "index.json")
    index_text = json.dumps({"specVersion": 1, "vectors": index}, indent=2) + "\n"
    if check:
        if not os.path.exists(index_path) or open(index_path, encoding="utf-8").read() != index_text:
            print("STALE    index.json")
            failures += 1
    else:
        with open(index_path, "w", encoding="utf-8") as fh:
            fh.write(index_text)

    if check and failures:
        print(f"\n{failures} vector(s) out of date -- run `python3 gen_vectors.py`")
        return 1
    print(f"\n{len(VECTORS)} vectors {'verified' if check else 'written'} -> {out_dir}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
