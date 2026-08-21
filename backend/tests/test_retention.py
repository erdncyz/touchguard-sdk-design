"""Retention: history expires, identity does not."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.models import AnalysisResult, Installation, RequestNonce, Session, User
from app.retention import purge

from .conftest import payload


def _age_everything(db, *, days: int) -> None:
    """Backdate the stored history, standing in for time passing."""
    when = datetime.now(UTC) - timedelta(days=days)
    db.execute(update(AnalysisResult).values(received_at=when))
    db.execute(update(Session).values(first_received_at=when, last_received_at=when))
    db.commit()


def test_history_past_the_window_is_deleted_and_identity_is_kept(api, db_session):
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id, user_id="user_a"))
    api.post(payload(installation_id=installation_id, user_id="user_a"))
    _age_everything(db_session, days=200)

    report = purge(db_session, now=datetime.now(UTC), retention_days=90)
    db_session.commit()

    assert report.results == 2
    assert report.sessions == 2
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 0
    # Installations and users survive. They hold no behavioral data, and deleting the installation
    # row would make a still-installed app look brand new on its next report.
    assert db_session.get(Installation, installation_id) is not None
    assert db_session.scalar(select(func.count()).select_from(User)) == 1


def test_recent_history_is_untouched(api, db_session):
    api.post(payload())
    report = purge(db_session, now=datetime.now(UTC), retention_days=90)
    assert report.results == 0
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 1


def test_an_old_session_still_receiving_reports_survives(api, db_session):
    """A long-lived session is not stale history. Only its expired *results* go."""
    session_id = uuid.uuid4()
    installation_id = uuid.uuid4()
    api.post(payload(installation_id=installation_id, session_id=session_id))
    _age_everything(db_session, days=200)
    api.post(payload(installation_id=installation_id, session_id=session_id))

    purge(db_session, now=datetime.now(UTC), retention_days=90)
    db_session.commit()

    assert db_session.get(Session, session_id) is not None
    assert db_session.scalar(select(func.count()).select_from(AnalysisResult)) == 1


def test_expired_nonces_are_swept(api, db_session):
    api.post(payload())
    db_session.execute(
        update(RequestNonce).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    db_session.commit()

    report = purge(db_session, now=datetime.now(UTC), retention_days=90)
    assert report.nonces == 1
    assert db_session.scalar(select(func.count()).select_from(RequestNonce)) == 0


def test_purge_is_idempotent(api, db_session):
    api.post(payload())
    _age_everything(db_session, days=200)

    first = purge(db_session, now=datetime.now(UTC), retention_days=90)
    db_session.commit()
    second = purge(db_session, now=datetime.now(UTC), retention_days=90)
    db_session.commit()

    assert first.results == 1
    assert second.results == 0
    assert second.sessions == 0
