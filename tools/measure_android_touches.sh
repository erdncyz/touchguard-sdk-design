#!/usr/bin/env bash
#
# Drive the sample app with injected taps on a real Android handset and print what Android reported.
#
# Why this exists: detection spec §5.5 forbids adding a signal on a hunch, and §6.3's threshold is
# only defensible against a *measured* margin. The iOS harness answered both questions on an iPhone,
# and the `areaResolved` gate that came out of it is calibrated on that handset's ~12.1 pt radius
# grid. Android's `getTouchMajor()` reports on a different grid — probably a finer one — so on
# Android the same gate may well stay open and `areaFlat` stay live. That is a measurement, not a
# guess, and this is how it gets measured.
#
# The injection is UIAutomator, which is not an approximation of Appium: Appium's Android driver
# *is* UiAutomator2, and `element.click` bottoms out in `UiAutomation.injectInputEvent` — the same
# call `UiDevice.click` and `adb shell input tap` make. So the events reaching the app take the same
# path a real automation suite's do.
#
# Usage:
#   tools/measure_android_touches.sh                 # first attached device, all four patterns
#   tools/measure_android_touches.sh <serial>        # a specific one (adb devices)
#   PATTERN=press tools/measure_android_touches.sh   # one pattern: taps | press | scripted | raw
#   KEEP=1 tools/measure_android_touches.sh          # leave the app installed and running
#
# The finger half needs your hand: the app stays installed, so open it, press "Reset (finger)", tap
# TAP TARGET a dozen times, and read the same block on screen. See docs/measurement-harness.md.

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GRADLE="$REPO/android-sdk/gradlew"
APP=com.touchguard.sample
TEST_PKG=com.touchguard.sample.test
CLASS=com.touchguard.sample.MeasureTouchesTest
RUNNER=androidx.test.runner.AndroidJUnitRunner
TAG=TGMEASURE

serial="${1:-}"
if [[ -z "$serial" ]]; then
    # Only "device" can run an instrumentation; "unauthorized" means the USB-debugging prompt has
    # not been accepted and "offline" means the daemon has it but cannot talk to it.
    serial="$(adb devices | awk '$2 == "device" { print $1; exit }')"
fi
if [[ -z "$serial" ]]; then
    echo "no attached Android device found." >&2
    echo "plug one in, unlock it, enable USB debugging, accept the prompt, then: adb devices" >&2
    adb devices >&2 || true
    exit 1
fi
echo "device: $serial  ($(adb -s "$serial" shell getprop ro.product.model | tr -d '\r')," \
     "Android $(adb -s "$serial" shell getprop ro.build.version.release | tr -d '\r'))"

case "${PATTERN:-all}" in
    taps)     methods=(twelveDefaultTaps) ;;
    press)    methods=(twelvePressesWithAFixedDuration) ;;
    scripted) methods=(twelveTapsAtDistinctCoordinatesWithIrregularSleeps) ;;
    raw)      methods=(twelveHandBuiltTapsLikeAdbInput) ;;
    all)      methods=(twelveDefaultTaps twelvePressesWithAFixedDuration \
                       twelveTapsAtDistinctCoordinatesWithIrregularSleeps \
                       twelveHandBuiltTapsLikeAdbInput) ;;
    *)        echo "PATTERN must be one of: taps press scripted raw all" >&2; exit 2 ;;
esac

echo "building and installing…"
ANDROID_SERIAL="$serial" "$GRADLE" -p "$REPO/android-sdk" \
    :sample-app:installDebug :sample-app:installDebugAndroidTest -q

# The screen has to be on and unlocked or the taps land on the lock screen, which is not the app.
adb -s "$serial" shell input keyevent KEYCODE_WAKEUP >/dev/null 2>&1 || true
adb -s "$serial" shell wm dismiss-keyguard >/dev/null 2>&1 || true

out="$(mktemp -t touchguard-measure)"
trap 'rm -f "$out"' EXIT

status=0
for method in "${methods[@]}"; do
    echo
    echo "running $method…"
    # Each pattern gets its own logcat window as well as its own in-process trace reset, so one
    # pattern's report cannot pick up another's samples. Run once and keep the output: re-running to
    # print a failure would inject the taps a second time.
    adb -s "$serial" logcat -c
    adb -s "$serial" shell am instrument -w -r \
        -e class "$CLASS#$method" "$TEST_PKG/$RUNNER" >"$out" 2>&1 || true

    # The report is printed to logcat under one tag: an instrumentation test's stdout does not
    # survive into `am instrument`'s output, and logcat does.
    report="$(adb -s "$serial" logcat -d -s "$TAG:I" | sed -n 's/^.*'"$TAG"'[^:]*: //p')"
    if [[ "$report" == *"====="* ]]; then
        echo "$report"
    else
        status=1
        echo "  no report came back for $method. Instrumentation output:" >&2
        cat "$out" >&2
    fi
    if grep -qE 'INSTRUMENTATION_(CODE: 0|RESULT: shortMsg)|FAILURES!!!' "$out"; then
        status=1
        echo "  the instrumentation reported a failure — see the output above the report." >&2
        grep -E 'Failure|Error|Exception|at com\.touchguard' "$out" >&2 || true
    fi
done

if [[ -z "${KEEP:-}" ]]; then
    adb -s "$serial" shell am force-stop "$APP" >/dev/null 2>&1 || true
fi

echo
echo "now the finger half: the app is installed, open it, press 'Reset (finger)',"
echo "tap TAP TARGET ~12 times by hand, and read the same block on screen."

exit $status
