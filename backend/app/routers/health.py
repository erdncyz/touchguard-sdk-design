"""Liveness and readiness.

Split, because they answer different questions and an orchestrator uses them differently:
`/healthz` asks "is this process alive?" and must not touch the database — otherwise a database
blip gets every container killed and restarted into the same blip. `/readyz` asks "should traffic be
sent here?" and does touch the database, because a process that cannot write is not ready.

Neither requires a credential, and neither reveals anything: no version, no counts, no
configuration. An unauthenticated endpoint should not be a reconnaissance tool.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from ..db import get_engine

log = logging.getLogger("touchguard.health")
router = APIRouter(tags=["health"], include_in_schema=False)


@router.get("/healthz", summary="Liveness — process only")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness — process plus database")
def readyz(response: Response) -> dict[str, str]:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - the reason is logged, never returned
        log.warning("readiness probe failed: %s", exc.__class__.__name__)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable"}
    return {"status": "ready"}
