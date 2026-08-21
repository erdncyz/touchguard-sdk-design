"""The operator console: three static files and nothing else.

This is a *client* of the read endpoints, not a second way into the data. It holds no session, sets
no cookie, and the server side of it has no database access at all — every number it displays came
back from `/v1/...` under the same operator credential a `curl` would use, which the browser holds
in `sessionStorage` and sends as `X-TG-Operator-Key`. That is the whole design, and deliberately so:

* **No server-side session.** A login form would mean a second credential path to secure, with its
  own cookie, CSRF and expiry story, guarding data that is already reachable with the operator key.
  The console adds a view, not an authority.
* **No key on the server, no key in the page.** Nothing here reads `operator_api_keys`. The key is
  typed in, kept in `sessionStorage` (gone when the tab closes, not shared with other tabs), and can
  be cleared from the header. A key baked into a template would be a key in the page source.
* **Reads, plus exactly one write.** `DELETE /v1/users/{id}` — cascading erasure, for a deletion
  request — is the only non-GET the page can issue, and it lives on that user's own page behind
  typing the id out. Nothing else: no configuration, no threshold, no re-classification, no ingest.
  The erasure is irreversible, which is why the gate is a value the operator has to reproduce rather
  than a dialog dismissed by reflex; `python -m app.cli` remains the other way to do it.

`no-store` comes from the app's own middleware, so behavioral history is not written to the disk
cache. The CSP below is why the page's script and styles are separate files rather than inline: with
`script-src 'self'` there is no `unsafe-inline` anywhere, so an operator id or a device model that
somehow contained markup still cannot execute — the page also builds every node with `textContent`.

Mounted only outside production unless `TG_OPERATOR_UI_IN_PRODUCTION=true`, the same posture as
`/docs`: useful by default where it is useful, an explicit decision where it matters.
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
