"""Read endpoints: authorization, the shapes, pagination, and erasure."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models import AnalysisResult, Installation, Session, User

from .conftest import Api, balanced_payload, make_settings, open_session, payload


def _seed(api: Api) -> dict:
    """One user on two installations, plus an unrelated anonymous install."""
    phone, tablet, anon = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    human_session, bot_session = uuid.uuid4(), uuid.uuid4()

    api.post(payload(installation_id=phone, session_id=human_session, user_id="user_a"))
    api.post(
        payload(
            installation_id=phone,
            session_id=human_session,
            user_id="user_a",
            classification="AUTOMATION",
            automation_score=0.91,
            confidence=0.78,
        )
    )
    api.post(
        payload(installation_id=tablet, session_id=bot_session, user_id="user_a", platform="ios")
    )
    api.post(payload(installation_id=anon, user_id=None, classification="UNKNOWN"))
    return {"phone": phone, "tablet": tablet, "anon": anon, "human_session": human_session}


# ------------------------------------------------------------------------------------------------
# Authorization
# ------------------------------------------------------------------------------------------------


def test_reads_require_the_operator_credential(api):
    assert api.get("/v1/users", operator=False).status_code == 401
    assert (
        api.get("/v1/users", headers={"X-TG-Operator-Key": "wrong"}, operator=False).status_code
        == 401
    )
    assert api.get("/v1/users").status_code == 200


def test_an_ingest_key_cannot_read(api):
    # The two credentials are separate precisely so an extracted client key cannot read history.
    from .conftest import SHARED_KEY

    response = api.get("/v1/users", headers={"X-TG-Operator-Key": SHARED_KEY}, operator=False)
    assert response.status_code == 401


def test_reads_are_closed_when_no_operator_key_is_configured(app_factory):
    # Failing shut, not open: the alternative is an unauthenticated endpoint that returns behavioral
    # history because someone forgot an environment variable.
    client = app_factory(make_settings(operator_api_keys=""))
    response = Api(client=client).get("/v1/users")
    assert response.status_code == 503
    assert "read endpoints are closed" in response.json()["error"]


# ------------------------------------------------------------------------------------------------
# Users
# ------------------------------------------------------------------------------------------------


def test_user_list_carries_counts_and_installation_totals(api):
    _seed(api)
    body = api.get("/v1/users").json()

    assert body["nextCursor"] is None
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["externalUserId"] == "user_a"
    assert item["installationCount"] == 2
    assert item["counts"] == {"HUMAN": 2, "AUTOMATION": 1, "UNKNOWN": 0}


def test_user_list_can_be_filtered_to_a_classification(api):
    _seed(api)
    api.post(payload(user_id="user_quiet"))

    automation = api.get("/v1/users", params={"classification": "AUTOMATION"}).json()
    assert [i["externalUserId"] for i in automation["items"]] == ["user_a"]

    human = api.get("/v1/users", params={"classification": "HUMAN"}).json()
    assert {i["externalUserId"] for i in human["items"]} == {"user_a", "user_quiet"}


def test_user_list_paginates_by_keyset(api):
    for index in range(5):
        api.post(payload(user_id=f"user_{index}"))

    first = api.get("/v1/users", params={"limit": 2}).json()
    assert len(first["items"]) == 2
    assert first["nextCursor"]

    second = api.get("/v1/users", params={"limit": 2, "cursor": first["nextCursor"]}).json()
    third = api.get("/v1/users", params={"limit": 2, "cursor": second["nextCursor"]}).json()

    seen = [i["externalUserId"] for page in (first, second, third) for i in page["items"]]
    assert len(seen) == 5
    assert len(set(seen)) == 5
    assert third["nextCursor"] is None


def test_a_malformed_cursor_is_a_400(api):
    assert api.get("/v1/users", params={"cursor": "not-base64!!"}).status_code == 400


def test_user_detail_lists_installations_and_sessions(api):
    ids = _seed(api)
    body = api.get("/v1/users/user_a").json()

    assert body["user"]["counts"]["AUTOMATION"] == 1
    assert {i["id"] for i in body["installations"]} == {str(ids["phone"]), str(ids["tablet"])}
    assert {i["platform"] for i in body["installations"]} == {"android", "ios"}
    assert len(body["recentSessions"]) == 2
    assert all(s["userId"] == "user_a" for s in body["recentSessions"])


def test_unknown_user_is_a_404(api):
    assert api.get("/v1/users/nobody").status_code == 404


# ------------------------------------------------------------------------------------------------
# Installations and sessions
# ------------------------------------------------------------------------------------------------


def test_installation_detail_returns_the_device_whitelist_and_recent_results(api):
    ids = _seed(api)
    body = api.get(f"/v1/installations/{ids['phone']}").json()

    assert body["installation"]["model"] == "Pixel 7"
    assert body["installation"]["userId"] == "user_a"
    assert body["counts"] == {"HUMAN": 1, "AUTOMATION": 1, "UNKNOWN": 0}
    # Most recent first — every question about behavior asks for the latest.
    assert body["recentResults"][0]["classification"] == "AUTOMATION"
    assert body["recentResults"][0]["automationScore"] == 0.91


def test_installation_detail_of_an_anonymous_install_has_no_user(api):
    ids = _seed(api)
    body = api.get(f"/v1/installations/{ids['anon']}").json()
    assert body["installation"]["userId"] is None
    assert body["counts"]["UNKNOWN"] == 1


def test_session_detail_is_chronological_and_exposes_clock_skew(api):
    ids = _seed(api)
    body = api.get(f"/v1/sessions/{ids['human_session']}").json()

    assert body["session"]["resultCount"] == 2
    assert [r["classification"] for r in body["results"]] == ["HUMAN", "AUTOMATION"]
    # Skew is surfaced rather than reconciled: the client clock is a number the client chose, and a
    # large disagreement with the server's is itself interesting.
    assert abs(body["results"][0]["clockSkewSeconds"]) < 60


def test_unknown_ids_are_404s(api):
    assert api.get(f"/v1/installations/{uuid.uuid4()}").status_code == 404
    assert api.get(f"/v1/sessions/{uuid.uuid4()}").status_code == 404


def test_a_non_uuid_id_is_a_400(api):
    assert api.get("/v1/sessions/not-a-uuid").status_code == 400


# ------------------------------------------------------------------------------------------------
# Stats
# ------------------------------------------------------------------------------------------------


def test_stats_summary_reports_distribution_not_a_verdict(api):
    _seed(api)
    body = api.get("/v1/stats/summary").json()

    assert body["totalResults"] == 4
    assert body["counts"] == {"HUMAN": 2, "AUTOMATION": 1, "UNKNOWN": 1}
    assert body["automationRate"] == 0.25
    assert body["uniqueInstallations"] == 3
    assert body["uniqueUsers"] == 1
    assert len(body["scoreHistogram"]) == 10
    assert body["scoreHistogram"][1]["count"] == 3  # three reports at 0.12
    assert body["scoreHistogram"][9]["count"] == 1  # the 0.91
    # Nothing in the response tells the caller what to do about any of it.
    assert "recommendation" not in body
    assert "block" not in body


def test_stats_summary_on_an_empty_database_does_not_divide_by_zero(api):
    body = api.get("/v1/stats/summary").json()
    assert body["totalResults"] == 0
    assert body["automationRate"] == 0.0


def test_stats_summary_counts_accessibility_sessions_separately(api):
    _seed(api)
    accessible = balanced_payload()
    accessible["contextFlags"]["accessibilityActive"] = True
    api.post(accessible)

    body = api.get("/v1/stats/summary").json()
    assert body["accessibilitySessions"] == 1
    # Counted, never penalised: the AUTOMATION total is unchanged by the accessibility report.
    assert body["counts"]["AUTOMATION"] == 1


# ------------------------------------------------------------------------------------------------
# Erasure
# ------------------------------------------------------------------------------------------------


def test_deleting_a_user_erases_the_behavioral_history(api, db_session):
    ids = _seed(api)

    receipt = api.delete("/v1/users/user_a")
    assert receipt.status_code == 200
    assert receipt.json()["deletedResults"] == 3
    assert receipt.json()["deletedSessions"] == 2
    assert receipt.json()["detachedInstallations"] == 2

    assert db_session.scalar(select(func.count()).select_from(User)) == 0
    assert api.get("/v1/users/user_a").status_code == 404

    # The anonymous install's data is untouched — it was never this user's.
    remaining = db_session.scalars(select(AnalysisResult)).all()
    assert len(remaining) == 1
    assert remaining[0].installation_id == ids["anon"]

    # Installations are detached, not deleted: the id belongs to an app install, not to the person,
    # and a still-installed app must not look brand new on its next report.
    phone = db_session.get(Installation, ids["phone"])
    assert phone is not None
    assert phone.user_id is None
    assert db_session.scalar(select(func.count()).select_from(Session)) == 1


def test_a_detached_installation_can_keep_reporting(api):
    ids = _seed(api)
    api.delete("/v1/users/user_a")

    response = api.post(payload(installation_id=ids["phone"], user_id=None))
    assert response.status_code == 202

    with open_session() as db:
        installation = db.get(Installation, ids["phone"])
        assert installation.user_id is None


def test_deleting_an_unknown_user_is_a_404(api):
    assert api.delete("/v1/users/nobody").status_code == 404
