#!/usr/bin/env bash
#
# Drive the example app with injected taps on a real iPhone and print what UIKit reported.
#
# Why this exists: detection spec §5.5 forbids adding a signal on a hunch, and §6.3's threshold is
# only defensible against a *measured* margin. Both questions — "does injected input really hold a
# tap uniformly on this hardware?" and "does a finger's contact patch vary?" — can only be answered
# on a handset. This runs the injected half of that comparison; the finger half needs your hand
# (see the last section of docs/measurement-harness.md).
#
# The injection is XCUITest, which is not an approximation of Appium: Appium's iOS driver *is*
# XCUITest. WebDriverAgent is an XCUITest bundle and `element.click` bottoms out in
# `XCUIElement.tap()`, so the events reaching the app take the same path.
#
# Usage:
#   tools/measure_ios_touches.sh                 # first connected device, all three patterns
#   tools/measure_ios_touches.sh <device-id>     # a specific one (xcrun devicectl list devices)
#   PATTERN=press tools/measure_ios_touches.sh   # one pattern: taps | press | scripted

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="$REPO/ios-sdk/ExampleApp/ExampleApp.xcodeproj"
TEAM="${DEVELOPMENT_TEAM:-H75Z7U427Y}"

device="${1:-}"
if [[ -z "$device" ]]; then
    # "connected" is the only state that can actually run a test bundle; "available (paired)" and
    # "unavailable" are devices this Mac knows but cannot reach. The model column contains spaces,
    # so pull the identifier by shape rather than by field number.
    device="$(xcrun devicectl list devices 2>/dev/null \
        | grep -E '(iPhone|iPad)' \
        | grep -Ew 'connected' \
        | grep -oE '[0-9A-F]{8}-([0-9A-F]{4}-){3}[0-9A-F]{12}' | head -1)"
fi
if [[ -z "$device" ]]; then
    echo "no connected iPhone or iPad found." >&2
    echo "plug one in, unlock it, trust this Mac, then: xcrun devicectl list devices" >&2
    exit 1
fi
echo "device: $device"

case "${PATTERN:-all}" in
    taps)     only=(-only-testing:MeasureUITests/MeasureUITests/testTwelveDefaultTaps) ;;
    press)    only=(-only-testing:MeasureUITests/MeasureUITests/testTwelvePressesWithAFixedDuration) ;;
    scripted) only=(-only-testing:MeasureUITests/MeasureUITests/testTwelveTapsAtDistinctCoordinatesWithIrregularSleeps) ;;
    all)      only=() ;;
    *)        echo "PATTERN must be one of: taps press scripted all" >&2; exit 2 ;;
esac

log="$(mktemp -t touchguard-measure)"
trap 'rm -f "$log"' EXIT

set +e
xcodebuild test \
    -project "$PROJECT" \
    -scheme ExampleApp \
    -destination "id=$device" \
    -allowProvisioningUpdates \
    "${only[@]}" \
    CODE_SIGNING_ALLOWED=YES \
    CODE_SIGNING_REQUIRED=YES \
    CODE_SIGN_STYLE=Automatic \
    DEVELOPMENT_TEAM="$TEAM" \
    >"$log" 2>&1
status=$?
set -e

# The reports are printed by the tests between ===== markers; everything else is xcodebuild noise.
if grep -q '^=====' "$log"; then
    echo
    sed -n '/^===== /,/^===== end/p' "$log"
else
    echo "the harness produced no report; last 40 lines of the build log:" >&2
    tail -40 "$log" >&2
fi

if [[ $status -ne 0 ]]; then
    echo >&2
    echo "xcodebuild exited $status (see above)." >&2
    exit $status
fi

echo
echo "now the finger half: the app is installed, open it, press 'Reset (finger)',"
echo "tap TAP TARGET ~12 times by hand, and read the same block on screen."
