"""The §93 relationship scenarios.

These are the questions the whole backend exists to answer — which user, which installation, which
session — so they are tested as data relationships rather than as endpoint responses.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.models import AnalysisResult, Installation, Session, User

from .conftest import Api, balanced_payload, make_settings, open_session, payload


def test_one_user_many_installations(api, db_session):
    """A phone and a tablet, same login. Two installation rows, one user."""
    phone, tablet = uuid.uuid4(), uuid.uuid4()
    api.post(payload(installation_id=phone, user_id="user_a"))
    api.post(payload(installation_id=tablet, user_id="user_a", platform="ios"))

    user = db_session.scalar(select(User).where(User.external_user_id == "user_a"))
    installations = db_session.scalars(
        select(Installation).where(Installation.user_id == user.id)
    ).all()
    assert {i.id for i in installations} == {phone, tablet}
    assert {i.platform for i in installations} == {"android", "ios"}
    assert db_session.scalar(select(func.count()).select_from(User)) == 1


def test_one_installation_many_sessions(api, db_session):
    installation_id = uuid.uuid4()
    sessions = [uuid.uuid4() for _ in range(3)]
    for session_id in sessions:
        api.post(payload(installation_id=installation_id, session_id=session_id))
        api.post(payload(installation_id=installation_id, session_id=session_id))

    rows = db_session.scalars(
        select(Session).where(Session.installation_id == installation_id)
    ).all()
    assert {r.id for r in rows} == set(sessions)
    assert all(r.result_count == 2 for r in rows)


def test_anonymous_traffic_creates_no_user_row(api, db_session):
    api.post(payload(user_id=None))
    assert db_session.scalar(select(func.count()).select_from(User)) == 0
    # The behavior is still recorded — it is simply attributed to nobody.
    result = db_session.scalars(select(AnalysisResult)).one()
    assert result.user_id is None
    assert result.installation_id is not None


def test_login_after_anonymous_use_links_the_installation_but_not_the_history(api, db_session):
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id, user_id=None, session_id=uuid.uuid4()))
    api.post(payload(installation_id=installation_id, user_id="user_b", session_id=uuid.uuid4()))

    user = db_session.scalar(select(User).where(User.external_user_id == "user_b"))
    installation = db_session.get(Installation, installation_id)
    assert installation.user_id == user.id

    # The pre-login report stays anonymous. Deciding that yesterday's anonymous behavior belongs to
    # a named person is a privacy judgement for the integrator (§65), not a default.
    attributions = sorted(
        (r.user_id is None) for r in db_session.scalars(select(AnalysisResult)).all()
    )
    assert attributions == [False, True]


def test_retroactive_linking_relabels_history_when_explicitly_enabled(app_factory):
    client = app_factory(make_settings(retroactive_user_linking=True))
    api = Api(client=client)
    installation_id = uuid.uuid4()

    api.post(payload(installation_id=installation_id, user_id=None, session_id=uuid.uuid4()))
    api.post(payload(installation_id=installation_id, user_id="user_c", session_id=uuid.uuid4()))

    with open_session() as db:
        user = db.scalar(select(User).where(User.external_user_id == "user_c"))
        results = db.scalars(select(AnalysisResult)).all()
        assert all(r.user_id == user.id for r in results)
        assert all(s.user_id == user.id for s in db.scalars(select(Session)).all())


def test_a_device_changing_hands_moves_the_installation_and_keeps_the_history(api, db_session):
    """A shared kiosk, or a resold phone. The installation follows whoever is logged in now;
    already-stored rows keep the user they were reported with."""
    installation_id = uuid.uuid4()
    api.post(
        payload(installation_id=installation_id, user_id="user_first", session_id=uuid.uuid4())
    )
    api.post(
        payload(installation_id=installation_id, user_id="user_second", session_id=uuid.uuid4())
    )

    first = db_session.scalar(select(User).where(User.external_user_id == "user_first"))
    second = db_session.scalar(select(User).where(User.external_user_id == "user_second"))
    installation = db_session.get(Installation, installation_id)

    assert installation.user_id == second.id
    owners = {r.user_id for r in db_session.scalars(select(AnalysisResult)).all()}
    assert owners == {first.id, second.id}


def test_a_session_id_cannot_be_grafted_onto_another_installation(api, db_session):
    # Either a client bug or an attempt to attach one install's history to another. Neither is
    # something to merge.
    session_id = uuid.uuid4()
    api.post(payload(installation_id=uuid.uuid4(), session_id=session_id))
    response = api.post(payload(installation_id=uuid.uuid4(), session_id=session_id))

    assert response.status_code == 409
    assert "different installation" in response.json()["error"]
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 1


def test_mixed_human_and_automation_history_is_kept_verbatim(api, db_session):
    installation_id = uuid.uuid4()
    session_id = uuid.uuid4()
    for classification, score in (
        ("HUMAN", 0.1),
        ("UNKNOWN", 0.5),
        ("AUTOMATION", 0.92),
        ("HUMAN", 0.2),
    ):
        api.post(
            payload(
                installation_id=installation_id,
                session_id=session_id,
                classification=classification,
                automation_score=score,
            )
        )

    results = db_session.scalars(select(AnalysisResult).order_by(AnalysisResult.id)).all()
    assert [r.classification.value for r in results] == [
        "HUMAN",
        "UNKNOWN",
        "AUTOMATION",
        "HUMAN",
    ]
    # The session's denormalized "latest" is the last report, not the worst one: this table records
    # what happened, and turning a history into a single risk verdict is the integrator's job.
    session = db_session.get(Session, session_id)
    assert session.latest_classification.value == "HUMAN"
    assert float(session.latest_automation_score) == 0.2
    assert session.result_count == 4


def test_device_fields_are_updated_in_place_not_forked(api, db_session):
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id))

    upgraded = payload(installation_id=installation_id)
    upgraded["device"]["osVersion"] = "15"
    upgraded["device"]["appVersion"] = "1.5.0"
    api.post(upgraded)

    installation = db_session.get(Installation, installation_id)
    assert installation.os_version == "15"
    assert installation.app_version == "1.5.0"
    assert db_session.scalar(select(func.count()).select_from(Installation)) == 1


def test_a_field_that_went_missing_does_not_erase_what_was_known(api, db_session):
    # A feature the OS stopped reporting is not a feature that changed (§31). Absence must not look
    # like a new device, and must never look like guilt.
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id))

    sparse = payload(installation_id=installation_id)
    sparse["device"] = {"platform": "android"}
    api.post(sparse)

    installation = db_session.get(Installation, installation_id)
    assert installation.device_model == "Pixel 7"
    assert installation.screen_width == 1080


def test_an_emulator_is_recorded_as_context_and_nothing_else(api, db_session):
    installation_id = uuid.uuid4()
    body = payload(installation_id=installation_id, classification="HUMAN")
    body["device"]["isEmulator"] = True
    api.post(body)

    installation = db_session.get(Installation, installation_id)
    assert installation.is_emulator is True
    # The verdict is stored exactly as reported. A simulator is where developers work, not evidence
    # of automation (§50) — nothing in the ingest path may upgrade a classification.
    assert db_session.scalars(select(AnalysisResult)).one().classification.value == "HUMAN"


def test_an_accessibility_session_is_stored_without_being_penalised(api, db_session):
    body = balanced_payload()
    body["contextFlags"]["accessibilityActive"] = True
    api.post(body)

    result = db_session.scalars(select(AnalysisResult)).one()
    assert result.context_flags["accessibilityActive"] is True
    # §49: an accessibility user is a real person using the OS as intended. The flag travels so an
    # integrator can apply its own policy; it never raises a score.
    assert result.classification.value == "HUMAN"
    assert float(result.automation_score) == 0.12
