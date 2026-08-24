"""The §93 relationship scenarios.

These are the questions the whole backend exists to answer — which user, which installation, which
session — so they are tested as data relationships rather than as endpoint responses.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.ingest import IDENTITY_REORDER_WINDOW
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

def test_logout_detaches_the_installation_and_keeps_the_user_history(api, db_session):
    """`clearUser()` keeps reporting with no userId. The device must stop being listed under the
    person who left it, while their own rows keep their attribution."""
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id, user_id="user_d", session_id=uuid.uuid4()))
    api.post(payload(installation_id=installation_id, user_id=None, session_id=uuid.uuid4()))

    user = db_session.scalar(select(User).where(User.external_user_id == "user_d"))
    installation = db_session.get(Installation, installation_id)

    assert installation.user_id is None
    assert {r.user_id for r in db_session.scalars(select(AnalysisResult)).all()} == {user.id, None}

    anonymous = api.client.get("/v1/installations", params={"identity": "anonymous"}).json()
    assert [i["id"] for i in anonymous["items"]] == [str(installation_id)]
    assert anonymous["items"][0]["userId"] is None
    identified = api.client.get("/v1/installations", params={"identity": "identified"}).json()
    assert identified["items"] == []

def test_a_logged_out_device_stays_in_the_users_own_history(api):
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id, user_id="user_e", session_id=uuid.uuid4()))
    api.post(payload(installation_id=installation_id, user_id=None, session_id=uuid.uuid4()))

    detail = api.client.get("/v1/users/user_e").json()
    assert [i["id"] for i in detail["installations"]] == [str(installation_id)]
    assert detail["installations"][0]["userId"] is None
    assert detail["user"]["installationCount"] == 1

    listed = api.client.get("/v1/users").json()["items"]
    assert [u["installationCount"] for u in listed] == [1]

def test_logging_back_in_reattaches_the_same_installation(api, db_session):
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id, user_id="user_f", session_id=uuid.uuid4()))
    api.post(payload(installation_id=installation_id, user_id=None, session_id=uuid.uuid4()))
    api.post(payload(installation_id=installation_id, user_id="user_f", session_id=uuid.uuid4()))

    user = db_session.scalar(select(User).where(User.external_user_id == "user_f"))
    assert db_session.get(Installation, installation_id).user_id == user.id
    assert db_session.scalar(select(func.count()).select_from(Installation)) == 1

def test_a_logout_is_not_undone_by_a_logged_in_report_that_arrives_after_it(api, db_session):
    """The reason a logged-out device used to sit in the console as still signed in.

    Tapping "log out" completes a gesture, so the SDK has a logged-in report in flight at the moment
    the logout report is sent. They are separate requests and nothing orders them, so the logged-in
    one can land second — and last-write-wins would then re-attach the person who just left. The
    client clock says which report was made first, and that is what decides.
    """
    installation_id = uuid.uuid4()
    tapped_at = int(datetime.now(UTC).timestamp() * 1000)

    api.post(
        payload(
            installation_id=installation_id,
            user_id="user_g",
            session_id=uuid.uuid4(),
            clientTimestamp=tapped_at,
        )
    )
    api.post(
        payload(
            installation_id=installation_id,
            user_id=None,
            session_id=uuid.uuid4(),
            clientTimestamp=tapped_at + 40,
        )
    )
    # The gesture report, delayed in the network and arriving after the logout it preceded.
    api.post(
        payload(
            installation_id=installation_id,
            user_id="user_g",
            session_id=uuid.uuid4(),
            clientTimestamp=tapped_at,
        )
    )

    user = db_session.scalar(select(User).where(User.external_user_id == "user_g"))
    assert db_session.get(Installation, installation_id).user_id is None
    # The late report is still stored, and still attributed to the user who made it. Only the
    # question of who is signed in *now* ignores it.
    assert sum(r.user_id == user.id for r in db_session.scalars(select(AnalysisResult))) == 2

def test_a_login_is_not_undone_by_an_anonymous_report_that_arrives_after_it(api, db_session):
    """The mirror image: the same race, the other way round, which is what a user sees as
    "I logged in and the console still says logged out"."""
    installation_id = uuid.uuid4()
    opened_at = int(datetime.now(UTC).timestamp() * 1000)

    api.post(
        payload(
            installation_id=installation_id,
            user_id="user_h",
            session_id=uuid.uuid4(),
            clientTimestamp=opened_at + 40,
        )
    )
    api.post(
        payload(
            installation_id=installation_id,
            user_id=None,
            session_id=uuid.uuid4(),
            clientTimestamp=opened_at,
        )
    )

    user = db_session.scalar(select(User).where(User.external_user_id == "user_h"))
    assert db_session.get(Installation, installation_id).user_id == user.id

def test_a_device_whose_clock_ran_backwards_is_not_stuck_with_the_wrong_user(api, db_session):
    """Out-of-order is only believed while the device is actively reporting.

    A phone whose clock jumps back a day would otherwise never be able to change hands again: every
    report it made would look older than the one on record. After a quiet interval the newest report
    wins regardless of what its clock claims.
    """
    installation_id = uuid.uuid4()
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    api.post(
        payload(
            installation_id=installation_id,
            user_id="user_i",
            session_id=uuid.uuid4(),
            clientTimestamp=now_ms,
        )
    )
    # The window is measured from when the server last heard from the device, so age it by hand.
    installation = db_session.get(Installation, installation_id)
    installation.last_seen_at = datetime.now(UTC) - IDENTITY_REORDER_WINDOW - timedelta(seconds=1)
    db_session.commit()

    api.post(
        payload(
            installation_id=installation_id,
            user_id=None,
            session_id=uuid.uuid4(),
            clientTimestamp=now_ms - 86_400_000,
        )
    )

    db_session.expire_all()
    assert db_session.get(Installation, installation_id).user_id is None

def test_a_session_id_cannot_be_grafted_onto_another_installation(api, db_session):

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

    assert db_session.scalars(select(AnalysisResult)).one().classification.value == "HUMAN"

def test_an_accessibility_session_is_stored_without_being_penalised(api, db_session):
    body = balanced_payload()
    body["contextFlags"]["accessibilityActive"] = True
    api.post(body)

    result = db_session.scalars(select(AnalysisResult)).one()
    assert result.context_flags["accessibilityActive"] is True

    assert result.classification.value == "HUMAN"
    assert float(result.automation_score) == 0.12
