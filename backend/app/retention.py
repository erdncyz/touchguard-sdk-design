"""Retention: delete behavioral history once it has stopped being useful.

Storing a classification forever is a liability with no upside. A verdict about how someone swiped
last spring cannot inform a risk decision today, so `TG_RETENTION_DAYS` (90 by default) is a
deletion deadline rather than an archive policy.

What gets deleted and what does not:

* `analysis_results` older than the window — gone, including the aggregate scores.
* `sessions` with no remaining results — gone; an empty session row is a record of nothing.
* `request_nonces` past their TTL — gone; they are only needed inside the replay window.
* `installations` and `users` — kept. They hold no behavioral data, and deleting an installation
  row would make a still-installed app look brand new on its next report. Erasing a *person* is a
  different operation with a different trigger: `DELETE /v1/users/{id}`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session as DbSession

from .models import AnalysisResult, RequestNonce, Session

log = logging.getLogger("touchguard.retention")


@dataclass(frozen=True)
class PurgeReport:
    cutoff: datetime
    results: int
    sessions: int
    nonces: int


def purge(db: DbSession, *, now: datetime, retention_days: int) -> PurgeReport:
    """Delete expired history. Idempotent, and safe to run concurrently with ingest."""
    cutoff = now - timedelta(days=retention_days)

    results = db.execute(delete(AnalysisResult).where(AnalysisResult.received_at < cutoff)).rowcount
    # After the results are gone, a session whose window has passed and that has no surviving
    # results is empty. Sessions still receiving reports are untouched whatever their start time.
    sessions = db.execute(
        delete(Session).where(
            Session.last_received_at < cutoff,
            ~exists(select(AnalysisResult.id).where(AnalysisResult.session_id == Session.id)),
        )
    ).rowcount
    nonces = db.execute(delete(RequestNonce).where(RequestNonce.expires_at < now)).rowcount

    report = PurgeReport(
        cutoff=cutoff, results=results or 0, sessions=sessions or 0, nonces=nonces or 0
    )
    if report.results or report.sessions or report.nonces:
        log.info(
            "retention purge cutoff=%s results=%d sessions=%d nonces=%d",
            report.cutoff.isoformat(),
            report.results,
            report.sessions,
            report.nonces,
        )
    return report
