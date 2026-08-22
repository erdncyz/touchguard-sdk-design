"""The operator console.

What is worth testing about a static page is not that it renders — a browser does that — but the
things that would quietly stop being true: that it asks for no credential and holds none, that it
can still issue exactly one write, and that the endpoints it fetches still exist. The last one is
the real regression risk: renaming a read endpoint would leave a page that loads and then shows
nothing, which no other test in this suite would catch.
"""

from __future__ import annotations

import re

import pytest

from app.routers.ui import STATIC_DIR

from .conftest import make_settings

ASSETS = ["/ui", "/ui/app.css", "/ui/app.js"]


@pytest.fixture
def js() -> str:
    """The console's script with its comments stripped.

    Stripped because the comments *name* the things these tests forbid — they explain why there is
    no `innerHTML` and no credential — and a scan that cannot tell an explanation from a call site
    would force the reasons to be deleted to keep the tests green. There are no `//` sequences
    inside string literals in that file, so removing line comments is safe here.
    """
    source = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    return re.sub(r"//.*", "", source)


# ------------------------------------------------------------------------------------------------
# Where it is served
# ------------------------------------------------------------------------------------------------


def test_the_console_is_served(client):
    response = client.get("/ui")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "TouchGuard" in response.text


@pytest.mark.parametrize("path", ASSETS)
def test_every_asset_the_page_references_is_served(client, path: str):
    assert client.get(path).status_code == 200


def test_the_console_is_served_in_production_too(app_factory):
    """No environment gate, because there is no longer anything for one to protect: the read
    endpoints are open everywhere, so withholding the page would hide a view, not an access."""
    production = app_factory(make_settings(environment="production", dev_shared_ingest_key=""))

    for path in ASSETS:
        assert production.get(path).status_code == 200


def test_the_console_is_not_in_the_openapi_schema(client):
    paths = client.get("/openapi.json").json()["paths"]

    # It is not part of the API contract an SDK or an integrator codes against.
    assert not [p for p in paths if p.startswith("/ui")]


# ------------------------------------------------------------------------------------------------
# What it is allowed to do
# ------------------------------------------------------------------------------------------------


def test_the_page_asks_for_no_credential(client):
    """Opening the URL is the whole interaction, so there is nothing to type and nothing to store.

    A key field reappearing here would mean the console had grown a credential the deployment does
    not have — see `app/routers/ui.py` for why it has none.
    """
    page = client.get("/ui").text
    assert "password" not in page
    assert "operator key" not in page.lower()

    script = client.get("/ui/app.js").text
    assert "X-TG-Operator-Key" not in script
    assert "sessionStorage" not in script
    assert "localStorage" not in script
    assert "document.cookie" not in script


def test_the_page_it_serves_can_actually_read(client):
    """The other half: with no credential in the page, the endpoints behind it must be open, or the
    console would render an error box on every load."""
    assert client.get("/ui").status_code == 200
    assert client.get("/v1/stats/summary").status_code == 200
    assert client.get("/v1/users").status_code == 200


def test_erasure_is_the_only_write_the_console_can_issue(js: str):
    """One write, and the tests say which one.

    The console reads; the single exception is `DELETE /v1/users/{id}` for a deletion request. This
    test is the boundary: it fails if a second non-GET appears, which is how "just one more button"
    gets noticed while it is still one button.
    """
    methods = set(re.findall(r"method:\s*'([A-Z]+)'", js))
    assert methods == {"DELETE"}, methods
    assert js.count("method:") == 1

    assert "/v1/results" not in js  # ingest is signed per installation; the console cannot sign
    for absent in ("POST", "PUT", "PATCH"):
        assert absent not in js, absent


def test_erasure_is_gated_behind_typing_the_id(js: str):
    """The gate is the whole safety property, and it is one comparison in one file.

    A `confirm()` dialog would satisfy a checklist and protect nobody: it is dismissed by reflex.
    Requiring the id to be reproduced is the same friction the CLI gets from being a command you
    have to write out.
    """
    assert "confirm(" not in js
    # The value must match the id exactly, and the button starts dead.
    assert "input.value.trim() !== externalUserId" in js
    assert "button.disabled = true" in js


def test_erasure_of_an_unknown_user_is_404_not_a_silent_success(client):
    # There is no credential in front of this, so the only thing standing between a mis-click and an
    # erasure is the typed-id gate above; what the server still owes is an honest answer.
    assert client.delete("/v1/users/whoever").status_code == 404


def test_the_detail_view_says_what_unknown_and_emulator_mean(js: str):
    """The wording is the feature here, not decoration.

    Two values in this console are routinely misread as accusations: `UNKNOWN`, which means
    *undecided* and is the normal state early in a session, and `isEmulator`, which is environment
    context carrying weight 0.0 (§50). The page therefore explains both in place, and a redesign
    that drops the explanations should fail a test rather than quietly ship a console that invites
    an operator to treat a real user as a bot.
    """
    assert "UNKNOWN means" in js
    assert "undecided" in js
    assert "never automation by itself" in js
    # The emulator badge must not borrow the alarm class the AUTOMATION pill uses.
    assert "badge context" in js
    assert "badge automation" not in js


def test_confidence_is_never_coloured_as_risk(js: str):
    """A high confidence is reassuring; a high automation score is the finding.

    `meter()` only paints red when the caller opts in, so the opt-in must appear on the score
    columns and never on the confidence ones — otherwise `confidence 0.95` renders in the same red
    as an automation verdict and reads as "very suspicious".
    """
    assert "meter(s.latestAutomationScore, true)" in js
    assert "meter(r.automationScore, true)" in js
    assert "meter(s.latestConfidence)" in js
    assert "meter(r.confidence)" in js


def test_the_console_builds_nodes_without_innerhtml(js: str):
    # User ids and device models are client-supplied strings. Rendering them as markup in a page
    # that displays behavioral history would be the worst place in the project for an XSS hole.
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "insertAdjacentHTML" not in js


def test_the_assets_carry_a_content_security_policy(client):
    for path in ASSETS:
        csp = client.get(path).headers["content-security-policy"]
        assert "script-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert "frame-ancestors 'none'" in csp


def test_the_page_is_not_cached_to_disk(client):
    # Inherited from the app's own middleware; asserted here because it is what keeps behavioral
    # history out of the browser cache on a shared machine.
    assert client.get("/ui").headers["cache-control"] == "no-store"


# ------------------------------------------------------------------------------------------------
# It reads the endpoints that actually exist
# ------------------------------------------------------------------------------------------------


def test_every_endpoint_the_console_fetches_is_a_real_route(client, js: str):
    """Guards against the silent failure: a renamed read endpoint leaves a page that loads and
    then displays nothing, because a 404 inside a fetch is not a 404 anyone sees."""
    referenced = {
        # `'/v1/users/' + id` in the source: the literal ends where the path parameter begins,
        # so a trailing slash means "…plus an id".
        path.rstrip("/")
        for path in re.findall(r"'(/v1/[^']*)'", js)
    }
    assert referenced, "the console fetches nothing — the extraction regex is wrong"

    # The published schema, not the router internals: it is the same surface an integrator reads.
    published = set(client.get("/openapi.json").json()["paths"])
    stripped = {re.sub(r"/\{[^}]+\}$", "", path) for path in published}

    for path in referenced:
        assert path in published or path in stripped, f"{path} is not a route"


def test_the_console_renders_a_seeded_user_end_to_end(api):
    """Not a browser test — a contract test.

    Every field the page reads by name is asserted present here, so a rename in `schemas.py` breaks
    a test instead of blanking a column nobody notices.
    """
    from .conftest import balanced_payload

    body = balanced_payload()
    assert api.post(body).status_code == 202

    stats = api.get("/v1/stats/summary").json()
    for field in (
        "totalResults", "counts", "automationRate", "uniqueInstallations", "uniqueUsers",
        "scoreHistogram", "accessibilitySessions", "emulatorInstallations",
    ):
        assert field in stats, field
    assert len(stats["scoreHistogram"]) == 10
    assert {"from", "to", "count"} <= set(stats["scoreHistogram"][0])

    page = api.get("/v1/users").json()
    assert {"items", "nextCursor"} <= set(page)
    user = page["items"][0]
    assert {"externalUserId", "installationCount", "counts", "lastSeenAt"} <= set(user)

    detail = api.get(f"/v1/users/{user['externalUserId']}").json()
    assert {"user", "installations", "recentSessions"} <= set(detail)

    installation = detail["installations"][0]
    assert {"id", "platform", "manufacturer", "model", "osVersion", "appVersion", "sdkVersion",
            "isEmulator", "lastSeenAt", "screenWidth", "screenHeight", "screenDensity",
            "deviceClass", "locale", "timezone", "firstSeenAt"} <= set(installation)

    installation_detail = api.get(f"/v1/installations/{installation['id']}").json()
    assert {"installation", "counts", "sessions", "recentResults"} <= set(installation_detail)

    session = installation_detail["sessions"][0]
    assert {"id", "latestClassification", "latestAutomationScore", "latestConfidence",
            "resultCount", "context", "lastReceivedAt", "startedAtClient", "firstReceivedAt",
            "installationId", "userId"} <= set(session)

    session_detail = api.get(f"/v1/sessions/{session['id']}").json()
    result = session_detail["results"][0]
    assert {"classification", "automationScore", "confidence", "gestureCount",
            "classificationReason", "action", "privacyMode", "signals", "contextFlags",
            "receivedAt", "clockSkewSeconds"} <= set(result)
    # The console reads `signal.availability` and `signal.value` for each of the five signals.
    assert {"value", "availability"} <= set(result["signals"]["timing"])


def test_the_console_can_see_a_logged_out_install(api, js: str):
    """The complaint this panel answers: "data arrives while logged in, stops after logout".

    It never stopped — a logged-out report carries no user id, so it could not appear in the only
    list the console had. The Installations panel is where it shows, so the panel's fetch, its
    filter, and every field it reads by name are asserted here.
    """
    from .conftest import balanced_payload

    body = balanced_payload(user_id=None)
    assert api.post(body).status_code == 202

    # The user list is empty — correctly so, and that emptiness is what looked like a stop.
    assert api.get("/v1/users").json()["items"] == []

    page = api.get("/v1/installations", params={"identity": "anonymous"}).json()
    assert {"items", "nextCursor"} <= set(page)
    row = next(i for i in page["items"] if i["id"] == body["installationId"])
    assert row["userId"] is None
    assert {"counts", "resultCount", "sessionCount", "manufacturer", "model", "platform",
            "osVersion", "isEmulator", "lastSeenAt"} <= set(row)
    assert row["resultCount"] >= 1

    assert "'/v1/installations'" in js
    assert "identity: dom.identity.value" in js


def test_the_erasure_receipt_carries_the_fields_the_console_reports(api):
    """The page prints the receipt back to the operator, so those four names are a contract.

    Renaming one would leave a message reading "Erased user_x: undefined results" — which is worse
    than no message, because it looks like the erasure half-failed.
    """
    from .conftest import balanced_payload

    body = balanced_payload()
    assert api.post(body).status_code == 202

    receipt = api.delete(f"/v1/users/{body['userId']}").json()
    assert {"externalUserId", "deletedResults", "deletedSessions",
            "detachedInstallations"} <= set(receipt)
    assert receipt["deletedResults"] >= 1
    # And it is really gone: the console navigates back to the list, which must no longer list it.
    assert body["userId"] not in [u["externalUserId"] for u in api.get("/v1/users").json()["items"]]


def test_the_console_shows_no_raw_touch_data_because_none_exists(api, js: str):
    """The privacy guarantee, restated where a dashboard would be tempted to break it.

    A UI is exactly where someone would later add "just show me the swipe path". There is nothing
    to show: the ingest schema has no field that can carry one, so the page cannot reference one.
    """
    # `pressureCapable` is fine and appears in the console: it is a tri-state capability flag, not a
    # measurement. What must not appear is anything that carries a *value* per touch.
    for forbidden in (
        "coordinates", "pressureValue", "pressureSamples", "gesturePath", "rawSamples",
        "touchSamples", "velocities",
    ):
        assert forbidden not in js, forbidden

    from .conftest import balanced_payload

    body = balanced_payload()
    api.post(body)
    dumped = api.get("/v1/sessions/" + body["sessionId"]).text
    for forbidden in ("\"pressure\"", "\"coordinates\"", "\"samples\""):
        assert forbidden not in dumped
