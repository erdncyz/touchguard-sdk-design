#!/usr/bin/env python3
"""Answer one question about a host app's integration: *are its reports actually landing?*

Runs on the **host**, not in the container, because most of what goes wrong is outside the backend:
the API bound to `127.0.0.1` where a phone cannot reach it, a base URL still pointing at yesterday's
DHCP lease, ATS blocking a plaintext LAN address, a stale ingest key. Those all look identical from
inside the app — nothing arrives — so this checks them one at a time and names the fix.

Two modes, and the second is the one to reach for while holding the phone:

    python3 tools/verify_ios_integration.py            # preflight + a signed round trip
    python3 tools/verify_ios_integration.py --watch    # live: print each report as it lands

The preflight deliberately includes **negative controls**. A check that only ever asserts 202 passes
just as happily against a backend with signature verification switched off, which is the one outcome
that would make the whole exercise meaningless: it would report "reports are landing" while proving
that anyone's reports would land. So it also confirms that a tampered body, a replayed nonce and a
stale timestamp are each rejected.

Everything it writes, it deletes: the synthetic user is erased through `DELETE /v1/users/{id}` before
exit, so the operator console is not left with a fake row that looks like a device.

Stdlib only, and Python 3.9 compatible, because the Mac's system Python is 3.9 and a verification
tool that needs its own environment set up first is a tool nobody runs.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent

# Compose's development defaults. None of these can exist in a production deployment: the app refuses
# to boot with a shared ingest key under TG_ENVIRONMENT=production.
DEFAULT_INGEST_KEY = "dev-shared-ingest-key"
DEFAULT_PROVISIONING_KEY = "dev-provisioning-key"

# The five the engine emits, and the five the backend's SignalsIn accepts. A sixth name in either
# place is a 400 on every BALANCED report, so this tool sends all five on purpose.
SIGNAL_NAMES = ("timing", "repetition", "trajectory", "coordinate", "environment")

PROBE_USER = "tg_verify_probe"


# ------------------------------------------------------------------------------------------------
# Output
# ------------------------------------------------------------------------------------------------

class Console:
    """Plain text with a pass/fail column. Colour only when stdout is a terminal."""

    def __init__(self) -> None:
        self.tty = sys.stdout.isatty()
        self.failures = 0
        self.warnings = 0

    def _paint(self, text: str, code: str) -> str:
        return "\033[%sm%s\033[0m" % (code, text) if self.tty else text

    def heading(self, text: str) -> None:
        print("\n" + self._paint(text, "1"))

    def ok(self, text: str, detail: str = "") -> None:
        print("  %s %s%s" % (self._paint("PASS", "32"), text, "  " + detail if detail else ""))

    def fail(self, text: str, fix: str = "") -> None:
        self.failures += 1
        print("  %s %s" % (self._paint("FAIL", "31"), text))
        if fix:
            print("       %s %s" % (self._paint("fix:", "33"), fix))

    def warn(self, text: str, fix: str = "") -> None:
        self.warnings += 1
        print("  %s %s" % (self._paint("WARN", "33"), text))
        if fix:
            print("       %s %s" % (self._paint("fix:", "33"), fix))

    def skip(self, text: str) -> None:
        print("  %s %s" % (self._paint("SKIP", "90"), text))

    def note(self, text: str) -> None:
        print("       " + text)


# ------------------------------------------------------------------------------------------------
# HTTP
# ------------------------------------------------------------------------------------------------

class Reply:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body

    def json(self):
        try:
            return json.loads(self.body.decode())
        except Exception:
            return None

    @property
    def text(self) -> str:
        return self.body.decode(errors="replace")[:400]


def request(url: str, method: str = "GET", body: bytes = None, headers: dict = None,
            timeout: float = 6.0) -> Reply:
    """One round trip. An HTTP error status is a Reply, not an exception — a 401 is data here.

    A transport failure (nothing listening, no route to host) raises, because that is a different
    kind of answer and the caller reports it differently.
    """
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return Reply(response.status, response.read())
    except urllib.error.HTTPError as error:
        return Reply(error.code, error.read())


# ------------------------------------------------------------------------------------------------
# Signing — the same construction as backend/app/security.py and the SDK's transport
# ------------------------------------------------------------------------------------------------

def sign(body: bytes, timestamp: int, nonce: str, key: str) -> str:
    signing_string = "%d.%s.%s" % (timestamp, nonce, hashlib.sha256(body).hexdigest())
    return hmac.new(key.encode(), signing_string.encode(), hashlib.sha256).hexdigest()


def signed_headers(body: bytes, installation: str, key: str, *,
                   timestamp: int = None, nonce: str = None) -> dict:
    timestamp = int(time.time() * 1000) if timestamp is None else timestamp
    nonce = str(uuid.uuid4()) if nonce is None else nonce
    return {
        "Content-Type": "application/json",
        "X-TG-Installation": installation,
        "X-TG-Timestamp": str(timestamp),
        "X-TG-Nonce": nonce,
        "X-TG-Signature": sign(body, timestamp, nonce, key),
    }


def envelope(installation: str, *, user_id: str = PROBE_USER, session: str = None,
             classification: str = "HUMAN", score: float = 0.21, extra: dict = None) -> bytes:
    """The body the SDK's transport produces, field for field.

    Serialized with sorted keys and no spaces so the bytes signed are the bytes sent — the signature
    binds the body by hash, so re-serializing between signing and sending is the classic way to make
    a valid signature fail.
    """
    now_ms = int(time.time() * 1000)
    body = {
        "schemaVersion": 1,
        "specVersion": 1,
        "sdkVersion": "1.0.0",
        "modelVersion": "1.0.0",
        "installationId": installation,
        "sessionId": session or str(uuid.uuid4()),
        "device": {
            "platform": "ios", "sdkVersion": "1.0.0", "manufacturer": "Apple",
            "model": "iPhone15,2", "osVersion": "18.0", "appVersion": "verify", "appBuild": "0",
            "screenWidth": 393, "screenHeight": 852, "screenDensity": 3.0, "refreshRate": 60.0,
            "locale": "tr-TR", "timezone": "Europe/Istanbul", "deviceClass": "phone",
            "isEmulator": True,
        },
        "classification": classification,
        "analysis": {
            "automationScore": score, "confidence": 0.78, "gestureCount": 12,
            "totalGesturesObserved": 12, "classificationReason": "SCORE_HUMAN",
        },
        "clientTimestamp": now_ms,
        "sessionStartedAt": now_ms - 30_000,
        "privacyMode": "BALANCED",
        "context": "NONE",
        # All five, so a rename on either side shows up here rather than in production.
        "signals": {name: {"availability": "AVAILABLE", "value": 0.1 + i * 0.05}
                    for i, name in enumerate(SIGNAL_NAMES)},
        "gestureTypeCounts": {"TAP": 8, "SWIPE": 4},
        "contextFlags": {"isEmulator": True, "accessibilityActive": False},
    }
    if user_id is not None:
        body["userId"] = user_id
    if extra:
        body.update(extra)
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


# ------------------------------------------------------------------------------------------------
# Discovery — what the app is configured to do, and what the machine is actually serving
# ------------------------------------------------------------------------------------------------

SKIP_DIRS = {".git", "node_modules", "Pods", "build", "DerivedData", ".build", "Carthage", ".venv"}


def find_app_config(explicit: str = None) -> Path:
    """Locate the host app's TouchGuard wiring.

    Searched for rather than hardcoded: this repo is the SDK, and the app that integrates it lives
    somewhere else on every machine. A bounded walk of the repo's sibling directories finds the usual
    layout (`~/dev/touchguard` next to `~/dev/MyApp`) without ever scanning a home directory.
    """
    if explicit:
        path = Path(explicit).expanduser()
        return path if path.is_file() else None

    env = os.environ.get("TOUCHGUARD_APP_CONFIG")
    if env and Path(env).expanduser().is_file():
        return Path(env).expanduser()

    for root in (REPO_ROOT.parent,):
        for depth_root, dirs, files in os.walk(root):
            relative_depth = len(Path(depth_root).relative_to(root).parts)
            if relative_depth >= 5:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                if name in ("TouchGuardManager.swift", "TouchGuardTransportSetup.swift"):
                    return Path(depth_root) / name
    return None


def read_app_config(path: Path) -> dict:
    """Pull the base URL and the ingest key out of the Swift source.

    A regex over source is a blunt instrument, and it is the right one here: the alternative is asking
    the user to retype values that already exist in the file, which is exactly how a check ends up
    verifying something the app is not doing.
    """
    text = path.read_text(errors="replace")
    found = {}
    # The local-rig URL and key live behind `#if DEBUG`, under whichever of these names the host app
    # uses. Several spellings because this file is the integrator's, not ours, and it gets renamed.
    url = re.search(
        # `= "https://…"` and `= URL(string: "https://…")` are both spellings integrations use.
        r'(?:ingestBaseURL|baseURL|backendBaseURL|localBaseURL)\s*(?::[^=\n]*)?=\s*'
        r'(?:URL\(string:\s*)?"([^"]*)"',
        text,
    )
    if url:
        found["base_url"] = url.group(1).rstrip("/")
    key = re.search(r'(?:devIngestKey|sharedIngestKey|ingestKey)\s*=\s*"([^"]+)"', text)
    if key:
        found["ingest_key"] = key.group(1)
    # An app that enrolls itself carries no key at all, which changes what is worth checking: there is
    # no constant to compare against the server, and the thing that can be wrong instead is
    # TG_SELF_ENROLLMENT_ENABLED being off on the deployment it points at.
    found["self_enrolls"] = bool(re.search(r'TouchGuardEnrollment|/enroll|"enroll"', text))
    # `return 5` inside a computed `reportInterval` counts as well as `= 5`.
    interval = re.search(r'(?:minimumReportInterval|reportInterval)[^=\n]*=\s*([0-9.]+)', text) \
        or re.search(r'(?:minimumReportInterval|reportInterval)\s*:?[^{]*\{[^}]*?return\s+([0-9.]+)', text, re.S)
    if interval:
        found["interval"] = float(interval.group(1))
    mode = re.search(r'privacyMode\s*=\s*\.(\w+)', text)
    if mode:
        found["privacy_mode"] = mode.group(1)
    # A literal `= true` is the simple case; a production integration computes it from whether a
    # backend URL resolved at all, which is equally correct and must not read as "off".
    found["remote_reporting"] = bool(
        re.search(r'enableRemoteReporting\s*=\s*(?!false\b)\S', text)
    )
    return found


def lan_addresses() -> list:
    """The machine's own LAN addresses, in the order a phone would most likely reach them."""
    addresses = []
    for interface in ("en0", "en1"):
        try:
            out = subprocess.run(["ipconfig", "getifaddr", interface],
                                 capture_output=True, text=True, timeout=4)
        except (OSError, subprocess.SubprocessError):
            continue
        value = out.stdout.strip()
        if value:
            addresses.append(value)
    return addresses


def published_ports() -> str:
    try:
        out = subprocess.run(
            ["docker", "ps", "--filter", "name=touchguard-api", "--format", "{{.Ports}}"],
            capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


LAN_OVERLAY_CMD = ("docker compose -f docker-compose.yml -f docker-compose.device.yml "
                   "up -d api      # then `docker compose down` when finished")


# ------------------------------------------------------------------------------------------------
# Preflight
# ------------------------------------------------------------------------------------------------

def check_environment(console: Console, config: dict, app_config_path: Path, app: dict) -> None:
    console.heading("1. What the app is configured to do")

    if app_config_path is None:
        console.skip("no host-app config found — pass --app-config <TouchGuardManager.swift>")
        console.note("without it this tool checks the backend, but not that the app agrees with it")
        return

    console.ok("app config", str(app_config_path))
    console.ok("app base URL", app.get("base_url", "<not found in source>"))

    if app.get("self_enrolls"):
        console.ok("credential", "the app carries none — it enrolls at the base URL and keeps the "
                                "key it is given in the keychain")
        if app.get("ingest_key"):
            # Both paths present. Harmless to compile, but a key constant is readable in the bundle
            # by anyone with the .ipa, so it should not survive into a store build.
            console.warn("the app also has a hardcoded ingest key, which ships in the binary",
                         "delete the constant; self-enrollment is what replaces it")
    elif app.get("ingest_key"):
        console.warn("the app signs with a hardcoded ingest key, readable in the bundle",
                     "either enroll at runtime (TG_SELF_ENROLLMENT_ENABLED) or have your own "
                     "backend call POST /v1/installations/{id}/key")

    if not app.get("remote_reporting"):
        console.fail("enableRemoteReporting is not set to true in the app config",
                     "config.enableRemoteReporting = true — without it the SDK never calls the "
                     "transport, so nothing can land")
    if app.get("privacy_mode") == "strict":
        console.warn("privacyMode is .strict, so reports carry no signal values or gesture counts",
                     "use .balanced while testing if you want to see the per-signal numbers")

    host = urlparse(app.get("base_url", "")).hostname or ""
    addresses = lan_addresses()
    if host in ("localhost", "127.0.0.1"):
        console.warn("the app points at localhost, which only works in the simulator",
                     "a real device needs this machine's LAN address: " +
                     (", ".join(addresses) or "run `ipconfig getifaddr en0`"))
    elif addresses and host not in addresses:
        # The single most common cause of "it worked yesterday": the lease moved.
        console.fail("the app's host %s is not one of this machine's addresses (%s)"
                     % (host, ", ".join(addresses)),
                     "update ingestBaseURL in %s — DHCP moves this" % app_config_path.name)
    elif addresses:
        console.ok("the app's host matches this machine", host)

    if app.get("interval"):
        console.ok("report interval", "%gs — expect roughly one row per %gs, not per gesture"
                   % (app["interval"], app["interval"]))


def check_reachability(console: Console, config: dict) -> bool:
    console.heading("2. Can the app reach the backend")

    ports = published_ports()
    if ports:
        console.ok("api container", ports)
    else:
        console.warn("no running container named touchguard-api",
                     "docker compose up -d api")

    base = config["base_url"]
    host = urlparse(base).hostname or ""
    try:
        reply = request(base + "/healthz", timeout=4)
    except Exception as error:
        # This is the failure the LAN overlay exists for, so name it precisely rather than
        # printing a socket error and leaving the operator to guess.
        detail = "nothing is listening on %s (%s)" % (base, error)
        if ports and "127.0.0.1" in ports and host not in ("127.0.0.1", "localhost"):
            console.fail(detail + " — the API is published on 127.0.0.1 only, so no phone "
                                  "and no LAN address can reach it", LAN_OVERLAY_CMD)
        else:
            console.fail(detail, "docker compose up -d api, and check the address the app uses")
        return False

    if reply.status == 200:
        console.ok("GET /healthz", base)
    else:
        console.fail("GET /healthz answered %d" % reply.status, "check the api container's logs")
        return False

    ready = request(base + "/readyz", timeout=6)
    if ready.status == 200:
        console.ok("GET /readyz", "the database answered too")
    else:
        console.fail("GET /readyz answered %d — the API is up but its database is not"
                     % ready.status, "docker compose up -d db, then restart api")

    if urlparse(base).scheme == "http" and host not in ("localhost", "127.0.0.1"):
        console.warn("the app will talk plaintext HTTP to %s" % host,
                     "fine for a LAN test rig with NSAllowsArbitraryLoads in the app's Info.plist; "
                     "never a release build")
    return True


def enroll(base: str, installation: str) -> Reply:
    """What the app itself does: claim this installation's key with no credential at all."""
    return request("%s/v1/installations/%s/enroll" % (base, installation), "POST",
                   headers={"Content-Type": "application/json"})


def key_for(console: Console, config: dict, installation: str) -> str:
    """The key this installation would sign with, obtained the way the app obtains it.

    An app that self-enrolls is checked against the endpoint it actually calls; anything else falls
    back to the shared development key. Falling back rather than failing matters: a deployment can
    legitimately have self-enrollment off and hand keys out through its own backend, and this tool
    still has to be able to prove that ingest works there.
    """
    if config.get("self_enroll"):
        minted = enroll(config["base_url"], installation)
        if minted.status == 201:
            secret = (minted.json() or {}).get("secret")
            if secret:
                return secret
        elif minted.status == 503 and not config.get("warned_enrollment_off"):
            config["warned_enrollment_off"] = True
            console.warn("the app enrolls itself, but this deployment has self-enrollment turned "
                         "off — every report it sends will be refused",
                         "set TG_SELF_ENROLLMENT_ENABLED=true and restart api, or give the app a "
                         "key some other way")
    return config["ingest_key"]


def check_round_trip(console: Console, config: dict) -> bool:
    console.heading("3. A signed report, exactly as the app sends one")

    base = config["base_url"]
    installation = str(uuid.uuid4())
    key = key_for(console, config, installation)
    body = envelope(installation)

    reply = request(base + "/v1/results", "POST", body,
                    signed_headers(body, installation, key))
    if reply.status == 202:
        console.ok("POST /v1/results", "202 accepted")
    elif reply.status == 401:
        console.fail("POST /v1/results answered 401 — the ingest key was not accepted",
                     "with self-enrollment: set TG_SELF_ENROLLMENT_ENABLED=true so the app can "
                     "claim its own key. Otherwise the app's key must match "
                     "TG_DEV_SHARED_INGEST_KEY, or issue one: python -m app.cli issue-key <uuid>")
        console.note(reply.text)
        return False
    elif reply.status == 400:
        # Worth its own branch: a schema rejection means the two sides disagree about a field name,
        # which no amount of retrying fixes and which the app would report as silence.
        console.fail("POST /v1/results answered 400 — the body and the schema disagree",
                     "compare the app's envelope against shared/schemas/telemetry.schema.json")
        console.note(reply.text)
        return False
    else:
        console.fail("POST /v1/results answered %d" % reply.status)
        console.note(reply.text)
        return False

    # The read endpoints take no credential — reaching the address is the whole requirement.
    read = request("%s/v1/users/%s" % (base, PROBE_USER))
    if read.status == 200:
        counts = (read.json() or {}).get("user", {}).get("counts", {})
        console.ok("read back", "the row is queryable: %s" % json.dumps(counts))
    else:
        console.fail("the report was accepted but is not readable (%d)" % read.status)

    return True


def check_rejections(console: Console, config: dict) -> None:
    """The controls that make a 202 mean something.

    Without these, this tool would print PASS against a backend that accepts anything at all — which
    is precisely the state you least want to be reassured about.
    """
    console.heading("4. Is the backend actually verifying (negative controls)")

    base = config["base_url"]
    installation = str(uuid.uuid4())
    key = key_for(console, config, installation)
    body = envelope(installation)

    tampered = request(base + "/v1/results", "POST", envelope(installation, score=0.99),
                       signed_headers(body, installation, key))
    _expect(console, tampered, 401, "a body that does not match its signature is rejected",
            "signature verification is not binding the body — check REQUIRE_HTTPS/auth settings")

    headers = signed_headers(body, installation, key)
    first = request(base + "/v1/results", "POST", body, headers)
    replay = request(base + "/v1/results", "POST", body, dict(headers))
    if first.status == 202 and replay.status == 409:
        console.ok("a replayed nonce is rejected", "409")
    else:
        console.fail("replay protection did not trigger (first %d, replay %d)"
                     % (first.status, replay.status),
                     "the nonce table is what stops a captured request being resent")

    stale = int((time.time() - 20 * 60) * 1000)
    old = request(base + "/v1/results", "POST", body,
                  signed_headers(body, installation, key, timestamp=stale))
    _expect(console, old, 401, "a 20-minute-old timestamp is rejected",
            "the replay window is not being enforced")

    unknown = envelope(installation, extra={"unexpectedField": "should be refused"})
    strayed = request(base + "/v1/results", "POST", unknown,
                      signed_headers(unknown, installation, key))
    _expect(console, strayed, 400, "an undeclared field is rejected",
            "extra='forbid' is what makes the schema's privacy guarantees more than advisory")

    naked = request(base + "/v1/results", "POST", body, {"Content-Type": "application/json"})
    # 400 or 401, and which one is not a security property: the signing headers are declared
    # *required* on the route, so request validation refuses the call before the auth dependency
    # runs. What matters is that it never reaches the database.
    _expect_any(console, naked, (400, 401), "an unsigned request is rejected",
                "unauthenticated ingest means anyone can write anyone's telemetry")


def _expect(console: Console, reply: Reply, status: int, description: str, consequence: str) -> None:
    _expect_any(console, reply, (status,), description, consequence)


def _expect_any(console: Console, reply: Reply, statuses: tuple, description: str,
                consequence: str) -> None:
    if reply.status in statuses:
        console.ok(description, str(reply.status))
    else:
        console.fail("%s — got %d, expected %s"
                     % (description, reply.status, " or ".join(str(s) for s in statuses)),
                     consequence)


def check_enrollment(console: Console, config: dict) -> None:
    """Self-enrollment: the path an app takes when the base URL is all it has been given.

    The interesting check is not that it mints a key — group 3 already signed with one. It is that
    enrollment happens **once**: if a second attempt succeeded, revoking a key would not stop a
    client, because it could simply enroll again.
    """
    console.heading("5. Self-enrollment (the app needs only the base URL)")

    base = config["base_url"]
    installation = str(uuid.uuid4())

    minted = enroll(base, installation)
    if minted.status == 503:
        console.skip("self-enrollment is disabled on this deployment")
        console.note("set TG_SELF_ENROLLMENT_ENABLED=true to let an app claim its own key with no "
                     "credential; leave it off if your own backend provisions keys instead")
        return
    if minted.status != 201:
        console.fail("POST /v1/installations/{id}/enroll answered %d" % minted.status)
        console.note(minted.text)
        return

    secret = (minted.json() or {}).get("secret")
    console.ok("enrolled with no credential", "201, secret shown once (%d chars)" % len(secret or ""))

    body = envelope(installation, user_id=None)
    reply = request(base + "/v1/results", "POST", body, signed_headers(body, installation, secret))
    _expect(console, reply, 202, "a report signed with the enrolled key is accepted",
            "the enrolled key does not work, which leaves a URL-only app with no way to report")

    again = enroll(base, installation)
    _expect(console, again, 409, "a second enrollment of the same installation is refused",
            "an installation that can re-enroll cannot be revoked, which is the one lever an "
            "operator has over a misbehaving client")
    if secret and secret in again.text:
        console.fail("the refusal echoed the live key back",
                     "no endpoint may read an existing key out; recovery is rotation")

    other = envelope(str(uuid.uuid4()), user_id=None)
    stolen = request(base + "/v1/results", "POST", other,
                     signed_headers(other, json.loads(other)["installationId"], secret))
    _expect(console, stolen, 401, "an enrolled key cannot sign another installation's report",
            "a key that signs for any installation is a fleet key, not a per-install one")


def check_provisioning(console: Console, config: dict) -> None:
    """The runtime key path an integrator's own backend uses when it will not trust an open endpoint."""
    console.heading("6. Credentialed key provisioning (the alternative to self-enrollment)")

    base = config["base_url"]
    installation = str(uuid.uuid4())
    provisioning = {"X-TG-Provisioning-Key": config["provisioning_key"]}

    minted = request("%s/v1/installations/%s/key" % (base, installation), "POST",
                     headers=provisioning)
    if minted.status == 503:
        console.skip("no provisioning credential configured on this deployment")
        console.note("set TG_PROVISIONING_API_KEYS to enable it, or keep using "
                     "`python -m app.cli issue-key` by hand")
        return
    if minted.status == 401:
        console.warn("the provisioning key was refused",
                     "pass --provisioning-key to match TG_PROVISIONING_API_KEYS")
        return
    if minted.status != 201:
        console.fail("POST /v1/installations/{id}/key answered %d" % minted.status)
        console.note(minted.text)
        return

    secret = (minted.json() or {}).get("secret")
    console.ok("minted a per-installation key", "201, secret shown once (%d chars)" % len(secret or ""))

    body = envelope(installation, user_id=None)
    reply = request(base + "/v1/results", "POST", body, signed_headers(body, installation, secret))
    _expect(console, reply, 202, "a report signed with the minted key is accepted",
            "the provisioned key does not work, which would leave the app with no usable credential")

    rotated = request("%s/v1/installations/%s/key" % (base, installation), "POST",
                      headers=provisioning)
    if rotated.status == 201 and (rotated.json() or {}).get("rotated") is True:
        stale_body = envelope(installation, user_id=None)
        stale = request(base + "/v1/results", "POST", stale_body,
                        signed_headers(stale_body, installation, secret))
        _expect(console, stale, 401, "rotation invalidates the previous key immediately",
                "two live keys for one installation is the state a stolen key wants")
    else:
        console.fail("a second mint did not report itself as a rotation")

    revoked = request("%s/v1/installations/%s/key" % (base, installation), "DELETE",
                      headers=provisioning)
    _expect(console, revoked, 200, "the key can be revoked",
            "revocation is the only remedy for a leaked per-installation key")


def cleanup(console: Console, config: dict) -> None:
    """Erase everything this tool wrote, so the console shows devices and not probes."""
    reply = request("%s/v1/users/%s" % (config["base_url"], PROBE_USER), "DELETE")
    if reply.status == 200:
        receipt = reply.json() or {}
        console.ok("cleaned up", "erased the probe user (%d results, %d sessions)"
                   % (receipt.get("deletedResults", 0), receipt.get("deletedSessions", 0)))
    elif reply.status == 404:
        console.ok("cleaned up", "nothing to erase")
    else:
        console.warn("could not erase the probe user (%d) — it may show in the console as a device"
                     % reply.status,
                     "curl -X DELETE %s/v1/users/%s" % (config["base_url"], PROBE_USER))
    # Installations provisioned above are left attached to no user and carry no behavioral rows once
    # their results are gone; `python -m app.cli purge` sweeps them with the retention window.


# ------------------------------------------------------------------------------------------------
# Watch — the mode to run while tapping the phone
# ------------------------------------------------------------------------------------------------

def watch(console: Console, config: dict, interval: float, quiet_after: float) -> int:
    """Poll the read endpoints and print each new report as it arrives.

    Every report shows in full, logged in or not: installations are discovered from
    `GET /v1/installations`, which lists an install whether or not a user is attached to it. That is
    the endpoint that matters here — a logged-out app keeps reporting with no user id, so discovering
    installations through the user list would print nothing for it and read as "reporting stopped".
    """
    base = config["base_url"]

    probe = request(base + "/v1/stats/summary")
    if probe.status != 200:
        console.fail("GET /v1/stats/summary answered %d" % probe.status)
        return 1

    total = (probe.json() or {}).get("totalResults", 0)
    seen_results = set()
    installations = set(config["installations"])
    console.heading("Watching %s — Ctrl-C to stop" % base)
    print("  %d result(s) already stored. Touch the app; new reports appear below." % total)
    print("  Expect UNKNOWN for roughly the first ten gestures — that is minimumGestures, "
          "not a failure.\n")

    # Prime the seen-set so pre-existing rows are not replayed as if they just arrived.
    for installation in list(installations):
        for row in _results_for(base, installation):
            seen_results.add(row["id"])
    for installation in _discover_installations(base):
        installations.add(installation)
        for row in _results_for(base, installation):
            seen_results.add(row["id"])

    printed = 0
    last_activity = time.time()
    warned_quiet = False

    # SIGTERM lands the same way Ctrl-C does, so a watcher left running under `nohup`, in a CI step or
    # in a background shell (where SIGINT is ignored outright) still prints its tally instead of
    # vanishing and leaving the operator unsure whether it ever saw anything.
    def _terminate(signum, frame):
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _terminate)
    except (ValueError, OSError):
        pass

    try:
        while True:
            time.sleep(interval)

            summary = request(base + "/v1/stats/summary")
            if summary.status != 200:
                print("  ! /v1/stats/summary answered %d" % summary.status)
                continue
            new_total = (summary.json() or {}).get("totalResults", 0)

            for installation in _discover_installations(base):
                installations.add(installation)

            fresh = []
            for installation in sorted(installations):
                for row in _results_for(base, installation):
                    if row["id"] not in seen_results:
                        seen_results.add(row["id"])
                        fresh.append(row)

            for row in sorted(fresh, key=lambda r: r.get("receivedAt") or ""):
                print("  " + _format_result(console, row))
                printed += 1

            landed = new_total - total
            if landed > len(fresh):
                # Counted but not printed: a report on an installation that appeared after this
                # round's discovery. It prints on the next poll rather than being lost.
                print("  %s +%d report(s) counted, detail on the next poll"
                      % (_stamp(), landed - len(fresh)))
            if landed:
                total = new_total
                last_activity = time.time()
                warned_quiet = False
            elif not warned_quiet and time.time() - last_activity > quiet_after:
                warned_quiet = True
                _quiet_hint(console, config, quiet_after)

    except KeyboardInterrupt:
        print("\n  stopped — %d new report(s) seen" % printed)
        return 0 if printed else 1


def _discover_installations(base: str) -> list:
    """Every installation the backend knows, with or without a user attached.

    Logged-out traffic is the case this exists for: it has no user to be walked down from, and the
    tool that only followed the user list therefore went quiet exactly when someone logged out.
    """
    reply = request("%s/v1/installations?limit=200" % base)
    if reply.status != 200:
        return []
    return [item["id"] for item in (reply.json() or {}).get("items", [])]


def _results_for(base: str, installation: str) -> list:
    reply = request("%s/v1/installations/%s?resultLimit=25" % (base, installation))
    if reply.status != 200:
        return []
    return (reply.json() or {}).get("recentResults", [])


def _format_result(console: Console, row: dict) -> str:
    verdict = row.get("classification", "?")
    colour = {"HUMAN": "32", "AUTOMATION": "31", "UNKNOWN": "33"}.get(verdict, "0")
    parts = [
        _stamp(row.get("receivedAt")),
        console._paint("%-10s" % verdict, colour),
        "score %.2f" % (row.get("automationScore") or 0.0),
        "conf %.2f" % (row.get("confidence") or 0.0),
        "gestures %-3d" % (row.get("gestureCount") or 0),
    ]
    if row.get("action"):
        parts.append("action=%s" % row["action"])
    if row.get("userId"):
        parts.append("user=%s" % row["userId"])
    signals = row.get("signals") or {}
    if signals:
        rendered = []
        for name in SIGNAL_NAMES:
            reading = signals.get(name)
            if not isinstance(reading, dict):
                continue
            value = reading.get("value")
            # "n/a" and 0.00 are different claims: an unavailable signal is not zero risk (§31).
            rendered.append("%s=%s" % (name[:4], "n/a" if value is None else "%.2f" % value))
        if rendered:
            parts.append("[" + " ".join(rendered) + "]")
    skew = row.get("clockSkewSeconds")
    if skew is not None and abs(skew) > 60:
        parts.append("skew %+ds" % int(skew))
    return "  ".join(parts)


def _stamp(iso: str = None) -> str:
    if iso:
        try:
            cleaned = iso.replace("Z", "+00:00")
            moment = datetime.fromisoformat(cleaned).astimezone()
            return moment.strftime("%H:%M:%S")
        except ValueError:
            pass
    return datetime.now().strftime("%H:%M:%S")


def _quiet_hint(console: Console, config: dict, seconds: float) -> None:
    print("\n  %s nothing has arrived in %ds. In order of likelihood:"
          % (console._paint("quiet:", "33"), int(seconds)))
    print("       1. fewer than ~10 gestures so far — the SDK is still answering UNKNOWN and "
          "reporting, so this should still produce rows")
    print("       2. the app is not calling start()/observe(), or enableRemoteReporting is false")
    print("       3. the app's base URL is not %s — check it, DHCP moves this machine's address"
          % config["base_url"])
    print("       4. the report interval throttles to one row every few seconds; keep touching")
    print("       5. look at the Xcode console: with debugLogging on, a refused report prints "
          "its status and the server's message\n")


# ------------------------------------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------------------------------------

def serve_lan(console: Console) -> None:
    """Re-publish the API on 0.0.0.0 with the device overlay.

    Behind an explicit flag because it is a real exposure decision, not a detail: while it is up,
    everything on that network can reach an API that speaks plaintext HTTP and serves /ui.
    """
    console.heading("Publishing the API on this machine's LAN")
    command = ["docker", "compose", "-f", "docker-compose.yml",
               "-f", "docker-compose.device.yml", "up", "-d", "api"]
    print("  $ " + " ".join(command))
    result = subprocess.run(command, cwd=str(REPO_ROOT))
    if result.returncode != 0:
        console.fail("the overlay did not come up", "run the command above by hand and read its output")
        return
    console.ok("published", "run `docker compose down` when you are finished testing")
    time.sleep(2)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check that a host app's TouchGuard reports are landing, and watch them arrive.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  python3 tools/verify_ios_integration.py                     preflight, then clean up after itself
  python3 tools/verify_ios_integration.py --serve-lan         publish on the LAN first, then check
  python3 tools/verify_ios_integration.py --watch             live view while you tap the phone
  python3 tools/verify_ios_integration.py --watch --installation <uuid>
                                                              …plus one the backend has not seen yet
""")
    parser.add_argument("--base-url", help="backend base URL; defaults to the app's configured one")
    parser.add_argument("--app-config", help="path to the host app's TouchGuardManager.swift")
    parser.add_argument("--ingest-key", help="shared dev ingest key (default: the app's)")
    parser.add_argument("--provisioning-key", default=os.environ.get("TG_PROVISIONING_KEY",
                                                                     DEFAULT_PROVISIONING_KEY))
    parser.add_argument("--watch", action="store_true", help="live-print reports as they land")
    parser.add_argument("--installation", action="append", default=[],
                        help="watch this installation id too, before it has reported; repeatable")
    parser.add_argument("--poll", type=float, default=2.0, help="watch poll interval, seconds")
    parser.add_argument("--quiet-after", type=float, default=30.0,
                        help="seconds of silence before printing troubleshooting hints")
    parser.add_argument("--serve-lan", action="store_true",
                        help="bring the API up on 0.0.0.0 with the device overlay first")
    parser.add_argument("--skip-cleanup", action="store_true",
                        help="leave the probe rows in place (they will show in /ui as a device)")
    args = parser.parse_args()

    # Line-buffered, always. `--watch` is a monitor, and a monitor whose output only appears when a
    # 8 KiB block fills is worse than no monitor at all the moment it is piped into a file or a tee.
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except AttributeError:
        pass

    console = Console()
    app_config_path = find_app_config(args.app_config)
    app = read_app_config(app_config_path) if app_config_path else {}

    base_url = args.base_url or app.get("base_url") or "http://localhost:8000"
    config = {
        "base_url": base_url.rstrip("/"),
        "ingest_key": args.ingest_key or app.get("ingest_key") or DEFAULT_INGEST_KEY,
        # An explicit --ingest-key is an instruction to sign with that key, so it turns enrollment off
        # for the round trip rather than being silently overridden by a minted one.
        "self_enroll": app.get("self_enrolls", False) and not args.ingest_key,
        "provisioning_key": args.provisioning_key,
        "installations": args.installation,
    }

    if args.serve_lan:
        serve_lan(console)

    if args.watch:
        if not check_reachability(console, config):
            return 1
        return watch(console, config, args.poll, args.quiet_after)

    print("TouchGuard integration check → %s" % config["base_url"])
    check_environment(console, config, app_config_path, app)
    if check_reachability(console, config):
        if check_round_trip(console, config):
            check_rejections(console, config)
            check_enrollment(console, config)
            check_provisioning(console, config)
        if not args.skip_cleanup:
            console.heading("7. Cleanup")
            cleanup(console, config)

    console.heading("Result")
    if console.failures:
        print("  %d failed check(s), %d warning(s). Fix the failures above, then re-run."
              % (console.failures, console.warnings))
        print("  Once it is green: python3 tools/verify_ios_integration.py --watch, "
              "then touch the app.")
        return 1
    print("  All checks passed%s." % (" (%d warning(s))" % console.warnings
                                      if console.warnings else ""))
    print("  Now run: python3 tools/verify_ios_integration.py --watch   and touch the app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
