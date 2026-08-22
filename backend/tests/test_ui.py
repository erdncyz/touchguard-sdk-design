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


def test_deletion_is_the_only_write_the_console_can_issue(js: str):
    """Every write is a delete, and there is one place in the file where a method is set.

    The console reads. The exceptions are two erasures — a device and a person — and they share a
    single `destroy()` primitive, so this assertion stays an equality on `method:` rather than a
    count that has to be raised each time a button is added. It fails the moment anything that is
    not a delete appears, which is how "just one more write" gets noticed while it is still one.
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
    have to write out. One comparison covers both forms because both are built by `eraseSection`.
    """
    assert "confirm(" not in js
    # The typed value must match the target exactly, and the button starts dead.
    assert "input.value.trim() !== token" in js
    assert "button.disabled = true" in js


def test_both_erasures_are_reachable_and_distinguishable(js: str):
    """Two erasures, and the page must not let them be confused for each other.

    A device erasure removes one install's history; a user erasure reaches every device that person
    signed into. Same red form, very different blast radius, so each states its own scope — and the
    device form exists at all because a logged-out install has no user id to delete by.
    """
    assert "'/v1/installations/'" in js
    assert "Erase this device" in js
    assert "Erase this user" in js
    assert "on every " in js  # the user form says its reach is not just this device
    assert "ingest key is kept" in js  # and the device form says what erasing does not undo


def test_erasure_of_something_unknown_is_404_not_a_silent_success(client):
    # There is no credential in front of either of these, so the only thing standing between a
    # mis-click and an erasure is the typed-id gate above; what the server still owes is an honest
    # answer rather than a 200 that erased nothing.
    assert client.delete("/v1/users/whoever").status_code == 404
    assert client.delete("/v1/installations/8f14e45f-ea16-4c2b-9c1a-5d7f0a3b6e21").status_code == 404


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


def test_the_console_shows_no_number_it_could_colour_as_an_accusation(js: str):
    """The page draws verdicts, not scores.

    `0.73` and `confidence 0.95` are the two values this console kept getting wrong: a high
    automation score is the finding, a high confidence is *reassuring*, and drawn in the same red
    bar they read identically. They are gone from the page rather than carefully coloured — the API
    still returns both, at `/docs`, for a reader who wants them.

    So the only thing left that carries colour is the classification pill, and the counts beside it.
    """
    assert "confidence" not in js.lower()
    assert "automationScore" not in js
    assert "meter(" not in js
    # The three pill classes are the whole colour vocabulary, and each is a verdict, not a number.
    assert "'pill ' + classification" in js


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


def test_the_console_renders_what_it_asks_for_end_to_end(api):
    """Not a browser test — a contract test.

    Every field the page reads by name is asserted present here, so a rename in `schemas.py` breaks
    a test instead of blanking a column nobody notices. The list is short because the page is: five
    fleet numbers, one row per device, one row per session.
    """
    from .conftest import balanced_payload

    body = balanced_payload()
    assert api.post(body).status_code == 202

    stats = api.get("/v1/stats/summary").json()
    for field in ("counts", "totalGestures", "uniqueInstallations"):
        assert field in stats, field
    assert stats["totalGestures"] >= 1

    page = api.get("/v1/installations").json()
    row = next(i for i in page["items"] if i["id"] == body["installationId"])
    assert {"id", "userId", "manufacturer", "model", "counts", "gestureCount", "sessionCount",
            "lastSeenAt"} <= set(row)
    assert row["gestureCount"] == body["analysis"]["gestureCount"]

    detail = api.get(f"/v1/installations/{body['installationId']}").json()
    assert {"installation", "counts", "sessions"} <= set(detail)
    installation = detail["installation"]
    assert {"userId", "platform", "osVersion", "appVersion", "sdkVersion", "isEmulator",
            "screenWidth", "screenHeight", "firstSeenAt", "lastSeenAt"} <= set(installation)

    session = detail["sessions"][0]
    assert {"latestClassification", "gestureCount", "counts", "startedAtClient",
            "firstReceivedAt"} <= set(session)
    assert session["gestureCount"] == body["analysis"]["gestureCount"]
    assert sum(session["counts"].values()) == 1


def test_gestures_are_counted_per_session_not_per_report(api):
    """The number an operator reads as "how much did this person touch".

    Every report re-states the whole in-memory gesture window, so summing `gestureCount` over
    reports counts the same taps once per report — a total that climbs while the phone lies on a
    desk. The honest figure is the largest window a session was ever seen holding, and those add up
    across sessions because a rotation clears the window.
    """
    from .conftest import balanced_payload

    installation = "8f14e45f-ea16-4c2b-9c1a-5d7f0a3b6e21"
    first = "11111111-1111-4111-8111-111111111111"
    second = "22222222-2222-4222-8222-222222222222"

    for gestures in (12, 18, 15):  # one session, three reports of a growing then trimmed window
        assert api.post(
            balanced_payload(installation_id=installation, session_id=first, gesture_count=gestures)
        ).status_code == 202
    assert api.post(
        balanced_payload(installation_id=installation, session_id=second, gesture_count=7)
    ).status_code == 202

    detail = api.get(f"/v1/installations/{installation}").json()
    per_session = {s["id"]: s["gestureCount"] for s in detail["sessions"]}
    assert per_session[first] == 18, "the largest window, not the sum of the three reports"
    assert per_session[second] == 7

    row = next(i for i in api.get("/v1/installations").json()["items"] if i["id"] == installation)
    assert row["gestureCount"] == 25, "per-session maxima, added up"
    assert api.get("/v1/stats/summary").json()["totalGestures"] == 25


def test_the_console_can_see_a_logged_out_install(api, js: str):
    """The complaint this list answers: "data arrives while logged in, stops after logout".

    It never stopped — a logged-out report carries no user id, so it cannot appear in `/v1/users` at
    all. The console lists *devices* for exactly that reason: one row per install, whether or not
    anyone is signed in, with the row labelled rather than left blank.
    """
    from .conftest import balanced_payload

    body = balanced_payload(user_id=None)
    assert api.post(body).status_code == 202

    # The user list is empty — correctly so, and that emptiness is what looked like a stop.
    assert api.get("/v1/users").json()["items"] == []

    page = api.get("/v1/installations").json()
    assert {"items", "nextCursor"} <= set(page)
    row = next(i for i in page["items"] if i["id"] == body["installationId"])
    assert row["userId"] is None
    assert row["resultCount"] >= 1

    # No filter to set: the one list the console draws already contains it.
    assert "'/v1/installations'" in js
    assert "logged out" in js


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
