"""The operator console: three static files and nothing else.

This is a *client* of the read endpoints, not a second way into the data. It holds no session, sets
no cookie, and the server side of it has no database access at all — every number it displays came
back from `/v1/...` exactly as a `curl` would get it. That is the whole design, and deliberately so:

* **No credential, anywhere.** There is no field to type a key into, no cookie, no
  `sessionStorage`, and nothing on the server to configure: the read endpoints are open (see
  `routers/read.py`), so the URL is the entire entry condition — open it and it works. The cost,
  accepted on purpose and the same trade as self-enrollment: whoever can reach this address reads
  every user's history and can erase users. Reachability is the access control: bind it to a network
  you trust.
* **No server-side session.** A login form would mean a credential path to secure, with its own
  cookie, CSRF and expiry story, guarding data that is already open. The console adds a view, not an
  authority.
* **Reads, plus exactly one write.** `DELETE /v1/users/{id}` — cascading erasure, for a deletion
  request — is the only non-GET the page can issue, and it lives on that user's own page behind
  typing the id out. Nothing else: no configuration, no threshold, no re-classification, no ingest.
  The erasure is irreversible, which is why the gate is a value the operator has to reproduce rather
  than a dialog dismissed by reflex; `python -m app.cli` remains the other way to do it.

`no-store` comes from the app's own middleware, so behavioral history is not written to the disk
cache. The CSP below is why the page's script and styles are separate files rather than inline: with
`script-src 'self'` there is no `unsafe-inline` anywhere, so a user id or a device model that
somehow contained markup still cannot execute — the page builds every node with `textContent` too.

Mounted in every environment: with no credential to configure there is nothing for a flag to gate
that reaching the port does not already grant.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(tags=["ui"], include_in_schema=False)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

#: Locked down to what the console actually needs: its own two assets and its own origin's API.
#: No inline script, no external anything, cannot be framed, cannot submit a form anywhere.
CSP = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "connect-src 'self'; "
    "img-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)

_HEADERS = {
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def _asset(name: str, media_type: str) -> FileResponse:
    return FileResponse(STATIC_DIR / name, media_type=media_type, headers=_HEADERS)


@router.get("/ui", summary="Operator console")
def console() -> FileResponse:
    return _asset("index.html", "text/html; charset=utf-8")


@router.get("/ui/app.css", summary="Console stylesheet")
def stylesheet() -> FileResponse:
    return _asset("app.css", "text/css; charset=utf-8")


@router.get("/ui/app.js", summary="Console script")
def script() -> FileResponse:
    return _asset("app.js", "text/javascript; charset=utf-8")
