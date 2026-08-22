"""Read endpoints: open access, the shapes, pagination, and erasure."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models import AnalysisResult, Installation, Session, User

from .conftest import Api, balanced_payload, open_session, payload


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
# Access
# ------------------------------------------------------------------------------------------------


def test_reads_take_no_credential(api):
    """Open by choice, so the console at `/ui` works from a URL and nothing else.

    Asserted rather than left implicit: this is the project's largest deliberate exposure, and a
    change that quietly puts a credential back in front of reads would break the one client that
    cannot supply one. If reads should close again, this test is the place that says so.
    """
    assert api.get("/v1/users").status_code == 200
    # A stray credential header is neither required nor rejected — nothing compares it to anything.
    assert api.get("/v1/users", headers={"X-TG-Operator-Key": "anything"}).status_code == 200


def test_erasure_takes_no_credential_either(api):
    api.post(payload(user_id="user_open"))
    assert api.delete("/v1/users/user_open").status_code == 200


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


def test_installation_list_includes_logged_out_installs(api):
    """The reason this endpoint exists.

    An app that has logged out keeps reporting with no user id, so its results cannot show up under
    any user — `/v1/users` is structurally blind to them. If this list ever stops carrying the
    anonymous install, logged-out traffic becomes invisible again even though it is being stored.
    """
    ids = _seed(api)
    body = api.get("/v1/installations").json()

    by_id = {i["id"]: i for i in body["items"]}
    assert set(by_id) == {str(ids["phone"]), str(ids["tablet"]), str(ids["anon"])}

    anon = by_id[str(ids["anon"])]
    assert anon["userId"] is None
    assert anon["counts"] == {"HUMAN": 0, "AUTOMATION": 0, "UNKNOWN": 1}
    assert anon["resultCount"] == 1
    assert anon["sessionCount"] == 1

    phone = by_id[str(ids["phone"])]
    assert phone["userId"] == "user_a"
    assert phone["model"] == "Pixel 7"
    assert phone["resultCount"] == 2


def test_installation_list_can_be_narrowed_to_login_state(api):
    ids = _seed(api)

    anonymous = api.get("/v1/installations", params={"identity": "anonymous"}).json()
    assert [i["id"] for i in anonymous["items"]] == [str(ids["anon"])]

    identified = api.get("/v1/installations", params={"identity": "identified"}).json()
    assert {i["id"] for i in identified["items"]} == {str(ids["phone"]), str(ids["tablet"])}


def test_a_users_erasure_leaves_their_device_listed_anonymously(api):
    """Erasure detaches an install rather than deleting it, and the list has to say so.

    Otherwise a device that is still reporting after a deletion request would vanish from every
    view, which is the same blind spot as logout with a worse cause.
    """
    ids = _seed(api)
    api.delete("/v1/users/user_a")

    anonymous = api.get("/v1/installations", params={"identity": "anonymous"}).json()
    assert str(ids["phone"]) in {i["id"] for i in anonymous["items"]}
    phone = next(i for i in anonymous["items"] if i["id"] == str(ids["phone"]))
    assert phone["userId"] is None
    # The results went with the user; the device row did not.
    assert phone["resultCount"] == 0


def test_installation_list_filters_by_classification_and_since(api):
    ids = _seed(api)

    unknown = api.get("/v1/installations", params={"classification": "UNKNOWN"}).json()
    assert [i["id"] for i in unknown["items"]] == [str(ids["anon"])]

    future = api.get("/v1/installations", params={"since": "2999-01-01T00:00:00Z"}).json()
    assert future["items"] == []


def test_installation_list_paginates_by_keyset(api):
    for _ in range(5):
        api.post(payload(installation_id=uuid.uuid4(), user_id=None))

    first = api.get("/v1/installations", params={"limit": 2}).json()
    assert len(first["items"]) == 2
    assert first["nextCursor"]

    second = api.get("/v1/installations", params={"limit": 2, "cursor": first["nextCursor"]}).json()
    third = api.get("/v1/installations", params={"limit": 2, "cursor": second["nextCursor"]}).json()

    seen = [i["id"] for page in (first, second, third) for i in page["items"]]
    assert len(seen) == 5
    assert len(set(seen)) == 5
    assert third["nextCursor"] is None


def test_a_malformed_installation_cursor_is_a_400(api):
    assert api.get("/v1/installations", params={"cursor": "not-base64!!"}).status_code == 400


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


def test_deleting_a_device_erases_that_install_and_nothing_else(api, db_session):
    ids = _seed(api)

    receipt = api.delete(f"/v1/installations/{ids['phone']}")
    assert receipt.status_code == 200
    assert receipt.json()["deletedResults"] == 2
    assert receipt.json()["deletedSessions"] == 1

    assert db_session.get(Installation, ids["phone"]) is None
    assert api.get(f"/v1/installations/{ids['phone']}").status_code == 404

    # The same person's other device is untouched: this is an erasure by install, not by person.
    assert db_session.get(Installation, ids["tablet"]) is not None
    remaining = {r.installation_id for r in db_session.scalars(select(AnalysisResult)).all()}
    assert remaining == {ids["tablet"], ids["anon"]}
    # And the user still exists — erasing a device is not a subject-access request.
    assert api.get("/v1/users/user_a").status_code == 200


def test_a_logged_out_device_can_be_erased_at_all(api):
    """The gap this endpoint closes.

    A logged-out install reports with no user id, so `DELETE /v1/users/{id}` cannot reach it — there
    is no id to delete by. Before this endpoint the only way to clear one was a database session.
    """
    anon = uuid.uuid4()
    api.post(payload(installation_id=anon, user_id=None))

    assert api.get("/v1/users").json()["items"] == []
    assert api.delete(f"/v1/installations/{anon}").status_code == 200
    assert [i["id"] for i in api.get("/v1/installations").json()["items"]] == []


def test_erasing_a_device_does_not_re_open_its_enrollment(api, db_session):
    """Data deletion must not be a way around revocation.

    `installation_keys` has no foreign key to `installations`, so the key survives the erasure and a
    second enrollment still answers 409. Otherwise anyone who can reach this open port could hand a
    revoked install a fresh key by deleting its history first.
    """
    from app.models import InstallationKey

    install = uuid.uuid4()
    api.post(payload(installation_id=install, user_id=None))
    db_session.add(InstallationKey(installation_id=install, secret="a" * 64))
    db_session.commit()

    receipt = api.delete(f"/v1/installations/{install}")
    assert receipt.status_code == 200
    # Stated in the receipt, not left to be inferred from the schema.
    assert receipt.json()["ingestKeyRetained"] is True

    with open_session() as db:
        assert db.get(InstallationKey, install) is not None


def test_deleting_an_unknown_device_is_a_404(api):
    assert api.delete(f"/v1/installations/{uuid.uuid4()}").status_code == 404


def test_a_non_uuid_device_id_is_a_400_on_delete_too(api):
    assert api.delete("/v1/installations/not-a-uuid").status_code == 400
