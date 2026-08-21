"""Operator CLI: `python -m app.cli <command>`.

Key provisioning lives in three places, for three different callers, over one implementation:

* this CLI, for local development, for the first key on a small deployment, and for manual recovery;
* `issue_key()` / `revoke_key()` in-process, for an integrator's backend that shares this database;
* `POST /v1/installations/{id}/key` (`app/routers/provision.py`), for an integrator's backend that
  does not — which is the fleet case, since a per-installation key has to be minted the first time
  each install asks for one and nobody runs a CLI a million times.

The endpoint is behind its own credential, distinct from ingest and operator, and closed unless
configured. What must stay true in all three is that the *app* never mints its own key: the
integrator's own authenticated backend decides the caller is a genuine install first (§95).

    python -m app.cli issue-key 3f0d...                # mint or rotate one installation's key
    python -m app.cli revoke-key 3f0d...               # refuse it from now on
    python -m app.cli purge                            # apply the retention window once
    python -m app.cli sign --secret KEY --body p.json  # print signed curl headers
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session as DbSession

from .config import get_settings
from .db import get_sessionmaker, init_engine
from .models import InstallationKey
from .retention import purge
from .security import (
    HEADER_INSTALLATION,
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    generate_secret,
    sign,
)


def issue_key(db: DbSession, installation_id: uuid.UUID, secret: str | None = None) -> str:
    """Mint or rotate an installation's ingest key. Returns the secret — the only time it is shown.

    Rotation overwrites in place and clears `revoked_at`, so the previous secret stops working the
    moment this returns. There is no grace period: a key is per installation, and the installation
    is told its new key by the same backend that rotated it.
    """
    secret = secret or generate_secret()
    row = db.get(InstallationKey, installation_id)
    if row is None:
        db.add(InstallationKey(installation_id=installation_id, secret=secret))
    else:
        row.secret = secret
        row.revoked_at = None
    db.commit()
    return secret


def revoke_key(db: DbSession, installation_id: uuid.UUID) -> bool:
    row = db.get(InstallationKey, installation_id)
    if row is None:
        return False
    row.revoked_at = datetime.now(UTC)
    db.commit()
    return True


def _cmd_issue_key(args: argparse.Namespace) -> int:
    with get_sessionmaker()() as db:
        secret = issue_key(db, uuid.UUID(args.installation_id))
    print(json.dumps({"installationId": args.installation_id, "secret": secret}, indent=2))
    print(
        "\nStore this now; it is not recoverable from the database in any other form.",
        file=sys.stderr,
    )
    return 0


def _cmd_revoke_key(args: argparse.Namespace) -> int:
    with get_sessionmaker()() as db:
        found = revoke_key(db, uuid.UUID(args.installation_id))
    if not found:
        print(f"no key for {args.installation_id}", file=sys.stderr)
        return 1
    print(f"revoked {args.installation_id}")
    return 0


def _cmd_purge(args: argparse.Namespace) -> int:
    settings = get_settings()
    days = args.retention_days if args.retention_days is not None else settings.retention_days
    with get_sessionmaker()() as db:
        report = purge(db, now=datetime.now(UTC), retention_days=days)
        db.commit()
    print(
        json.dumps(
            {
                "cutoff": report.cutoff.isoformat(),
                "deletedResults": report.results,
                "deletedSessions": report.sessions,
                "deletedNonces": report.nonces,
            },
            indent=2,
        )
    )
    return 0


def _cmd_sign(args: argparse.Namespace) -> int:
    """Print the four headers for a signed request, so the quickstart curl is copy-pasteable."""
    body = Path(args.body).read_bytes()
    payload = json.loads(body)
    installation_id = args.installation_id or payload.get("installationId")
    if not installation_id:
        print("--installation-id is required when the body has no installationId", file=sys.stderr)
        return 1

    timestamp = (
        args.timestamp if args.timestamp is not None else int(datetime.now(UTC).timestamp() * 1000)
    )
    nonce = args.nonce or uuid.uuid4().hex
    signature = sign(args.secret, timestamp, nonce, body)

    # One line, not four: this way the output works both pasted into a curl command and captured
    # with `HDRS=$(... sign ...)`, where embedded newlines would each be read as a separate word.
    print(
        " ".join(
            f"-H '{name}: {value}'"
            for name, value in (
                (HEADER_INSTALLATION, installation_id),
                (HEADER_TIMESTAMP, timestamp),
                (HEADER_NONCE, nonce),
                (HEADER_SIGNATURE, signature),
            )
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("issue-key", help="mint or rotate an installation's ingest key")
    p.add_argument("installation_id")
    p.set_defaults(func=_cmd_issue_key)

    p = sub.add_parser("revoke-key", help="revoke an installation's ingest key")
    p.add_argument("installation_id")
    p.set_defaults(func=_cmd_revoke_key)

    p = sub.add_parser("purge", help="apply the retention window once")
    p.add_argument("--retention-days", type=int, default=None)
    p.set_defaults(func=_cmd_purge)

    p = sub.add_parser("sign", help="print signed request headers for a body file")
    p.add_argument("--secret", required=True)
    p.add_argument("--body", required=True)
    p.add_argument("--installation-id", default=None)
    p.add_argument("--timestamp", type=int, default=None)
    p.add_argument("--nonce", default=None)
    p.set_defaults(func=_cmd_sign)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "sign":
        # `sign` is pure crypto over a local file and must work with no database reachable.
        init_engine(get_settings())
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
