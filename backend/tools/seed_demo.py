"""Post a small, plausible fleet at a running backend, so the operator console has something to
show before a real SDK is wired up.

A development tool, deliberately outside the `app` package: it is not shipped, not imported by the
app, and it refuses to talk to anything that is not localhost unless `--i-know-what-i-am-doing` is
passed. It signs with the shared dev ingest key, which cannot exist in production (the app refuses
to boot with one), so there is no configuration here that could work against a real deployment by
accident.

The numbers are made up but not arbitrary — they are the shapes the detection engine actually
produces, because a dashboard that only ever shows tidy data teaches the wrong thing:

* most installations are human, with scores scattered low and confidence high
* two are automation: high score, and the *distribution* is the tell, not any single report
* one is an accessibility user with a highish score and damped confidence → UNKNOWN, never
  AUTOMATION (§49). It is in here specifically so the console shows what a near-miss looks like
* one is an emulator, classified HUMAN — environment is context, never risk (§50)
* one reports anonymously (no `userId`), which is a valid state, not an error
* every row lands with `received_at` = now, because that is the server clock; the spread in the
  client timestamps shows up in the console as `clockSkewSeconds` and nowhere else

Usage:

    docker compose run --rm -T api python tools/seed_demo.py --url http://api:8000
    docker compose run --rm -T api python tools/seed_demo.py --url http://api:8000 --results 200
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.security import (  # noqa: E402  - after the path shim above
    HEADER_INSTALLATION,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    sign,
)

LOCAL_HOSTS = ("localhost", "127.0.0.1", "api", "testserver")


@dataclass
class Profile:
    """One installation and the kind of behavior it reports."""

    label: str
    user_id: str | None
    platform: str
    manufacturer: str
    model: str
    os_version: str
    classification: str
    score_range: tuple[float, float]
    confidence_range: tuple[float, float]
    is_emulator: bool = False
    accessibility: bool = False
    pressure_capable: bool = True
    sessions: int = 2
    #: A fresh installation id per run: the SDK's is a random UUID minted on the device, and
    #: re-running the seeder is a new set of installs, not the same ones reporting again.
    installation_id: str = field(default_factory=lambda: str(uuid.uuid4()))


PROFILES = [
    Profile(
        label="everyday human, Pixel",
        user_id="user_ayse",
        platform="android",
        manufacturer="Google",
        model="Pixel 7",
        os_version="14",
        classification="HUMAN",
        score_range=(0.04, 0.22),
        confidence_range=(0.72, 0.94),
        sessions=3,
    ),
    Profile(
        label="everyday human, iPhone",
        user_id="user_mehmet",
        platform="ios",
        manufacturer="Apple",
        model="iPhone14,3",
        os_version="17.4",
        classification="HUMAN",
        score_range=(0.05, 0.26),
        confidence_range=(0.68, 0.91),
        sessions=2,
    ),
    Profile(
        label="fast human — the false positive this SDK must not produce",
        user_id="user_mehmet",  # same person, second device
        platform="android",
        manufacturer="Samsung",
        model="SM-S918B",
        os_version="14",
        classification="HUMAN",
        score_range=(0.14, 0.29),
        confidence_range=(0.63, 0.88),
    ),
    Profile(
        label="accessibility user — high score, damped confidence, so UNKNOWN not AUTOMATION",
        user_id="user_kerem",
        platform="android",
        manufacturer="Xiaomi",
        model="2201123G",
        os_version="13",
        classification="UNKNOWN",
        score_range=(0.55, 0.74),
        confidence_range=(0.22, 0.48),
        accessibility=True,
    ),
    Profile(
        label="emulator, real person driving it — context, never risk",
        user_id="user_dev",
        platform="android",
        manufacturer="Google",
        model="sdk_gphone64_arm64",
        os_version="15",
        classification="HUMAN",
        score_range=(0.08, 0.24),
        confidence_range=(0.61, 0.85),
        is_emulator=True,
    ),
    Profile(
        label="scripted taps, no pressure reported — injected events",
        user_id="user_farm_a",
        platform="android",
        manufacturer="unknown",
        model="Android SDK built for x86",
        os_version="11",
        classification="AUTOMATION",
        score_range=(0.82, 0.96),
        confidence_range=(0.78, 0.93),
        pressure_capable=False,
        sessions=3,
    ),
    Profile(
        label="record and replay of a real gesture",
        user_id="user_farm_b",
        platform="ios",
        manufacturer="Apple",
        model="iPhone13,2",
        os_version="16.6",
        classification="AUTOMATION",
        score_range=(0.78, 0.93),
        confidence_range=(0.7, 0.9),
    ),
    Profile(
        label="anonymous — reporting before login, a valid state",
        user_id=None,
        platform="android",
        manufacturer="OnePlus",
        model="CPH2451",
        os_version="14",
        classification="UNKNOWN",
        score_range=(0.3, 0.6),
        confidence_range=(0.3, 0.58),
    ),
]

REASONS = {
    "HUMAN": "SCORE_HUMAN",
    "AUTOMATION": "SCORE_AUTOMATION",
    "UNKNOWN": "LOW_CONFIDENCE",
}


def envelope(profile: Profile, session_id: str, when: datetime, rng: random.Random) -> dict:
    score = round(rng.uniform(*profile.score_range), 3)
    confidence = round(rng.uniform(*profile.confidence_range), 3)
    gestures = rng.randint(10, 60)

    # BALANCED so the console has signal values to display. The SDK's own default is STRICT; that
    # is the mode with nothing but the four aggregate numbers, and it is what a production host
    # should send unless it has decided otherwise.
    return {
        "schemaVersion": 1,
        "installationId": profile.installation_id,
        "sessionId": session_id,
        "userId": profile.user_id,
        "device": {
            "platform": profile.platform,
            "manufacturer": profile.manufacturer,
            "model": profile.model,
            "osVersion": profile.os_version,
            "appVersion": "1.4.0",
            "screenWidth": 1080,
            "screenHeight": 2400,
            "screenDensity": 2.625,
            "locale": "tr-TR",
            "timezone": "Europe/Istanbul",
            "deviceClass": "phone",
            "isEmulator": profile.is_emulator,
            "sdkVersion": "1.0.0",
        },
        "classification": profile.classification,
        "clientTimestamp": int(when.timestamp() * 1000),
        "privacyMode": "BALANCED",
        "context": rng.choice([None, "CHECKOUT", "LOGIN", "PAYMENT"]),
        "action": rng.choice([None, None, "PAYMENT_CONFIRM", "LOGIN_SUBMIT"]),
        "analysis": {
            "automationScore": score,
            "confidence": confidence,
            "gestureCount": gestures,
            "totalGesturesObserved": gestures + rng.randint(0, 12),
            "classificationReason": REASONS[profile.classification],
        },
        "signals": {
            "timing": {"value": round(min(1.0, score + rng.uniform(-0.1, 0.1)), 3),
                       "availability": "AVAILABLE"},
            "repetition": {"value": round(min(1.0, max(0.0, score + rng.uniform(-0.15, 0.15))), 3),
                           "availability": "AVAILABLE"},
            "trajectory": {"value": round(min(1.0, max(0.0, score + rng.uniform(-0.2, 0.1))), 3),
                           "availability": "AVAILABLE"},
            "coordinate": {"value": round(min(1.0, max(0.0, score + rng.uniform(-0.2, 0.2))), 3),
                           "availability": "AVAILABLE"},
            # Unavailable is not suspicious: a missing feature must never raise risk (§31).
            "environment": ({"value": None, "availability": "UNAVAILABLE"}
                            if profile.pressure_capable
                            else {"value": 0.9, "availability": "AVAILABLE"}),
        },
        "gestureTypeCounts": {"TAP": rng.randint(4, 30), "SWIPE": rng.randint(0, 20)},
        "contextFlags": {
            "isEmulator": profile.is_emulator,
            "accessibilityActive": profile.accessibility,
            "pressureCapable": profile.pressure_capable,
            "areaCapable": profile.pressure_capable,
        },
    }


def post(url: str, secret: str, body: dict) -> int:
    raw = json.dumps(body).encode()
    timestamp = int(datetime.now(UTC).timestamp() * 1000)
    nonce = uuid.uuid4().hex
    request = urllib.request.Request(
        url.rstrip("/") + "/v1/results",
        data=raw,
        headers={
            "Content-Type": "application/json",
            HEADER_INSTALLATION: body["installationId"],
            HEADER_TIMESTAMP: str(timestamp),
            HEADER_NONCE: nonce,
            HEADER_SIGNATURE: sign(secret, timestamp, nonce, raw),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        print(f"  {error.code}: {error.read().decode()[:300]}")
        return error.code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://api:8000")
    parser.add_argument("--secret", default="dev-shared-ingest-key")
    parser.add_argument("--results", type=int, default=60, help="approximate total to send")
    parser.add_argument("--seed", type=int, default=7, help="fixed, so a re-run is comparable")
    parser.add_argument("--i-know-what-i-am-doing", action="store_true")
    args = parser.parse_args()

    host = urlparse(args.url).hostname
    if host not in LOCAL_HOSTS and not args.i_know_what_i_am_doing:
        parser.error(f"{host} is not local; this tool writes fabricated telemetry")

    rng = random.Random(args.seed)
    now = datetime.now(UTC)
    per_session = max(1, args.results // sum(p.sessions for p in PROFILES))
    sent = 0

    for profile in PROFILES:
        print(f"{profile.label}\n  installation {profile.installation_id}")
        for _ in range(profile.sessions):
            session_id = str(uuid.uuid4())
            # Only the *client* timestamps are spread; `received_at` is the server clock and is
            # therefore now, for every row, however far back these are dated. That is not a
            # limitation of the seeder — it is the property the schema exists to preserve, and the
            # console shows the difference as `clockSkewSeconds`. Kept to minutes so the skew reads
            # as ordinary latency rather than looking like a bug in the dashboard.
            start = now - timedelta(minutes=rng.uniform(1, 12))
            for step in range(per_session):
                when = start + timedelta(seconds=step * rng.uniform(20, 90))
                status = post(args.url, args.secret, envelope(profile, session_id, when, rng))
                if status != 202:
                    return 1
                sent += 1
            print(f"  session {session_id}  ({per_session} results)")

    print(f"\n{sent} results across {len(PROFILES)} installations. Open {args.url}/ui")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
