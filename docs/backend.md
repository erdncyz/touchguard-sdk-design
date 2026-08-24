# Backend

The optional reference backend. It answers the product
question — *which user, on which installation, on which device, in which session, behaved like a
human or like automation?* — by storing aggregates only.

The backend is **optional**. The SDK is local-first and fully functional with no network.

It is implemented and tested: 165 pytest tests, green on SQLite (the fast suite) and against real
PostgreSQL 16 (the migration, index and `jsonb` suite). Every design statement below describes code
in `backend/`, not an intention. Its security properties are itemised with their evidence in
[`hardening.md`](hardening.md).

## Running it

```bash
docker compose up -d api        # starts db, waits for pg_isready, migrates, then serves :8000
curl localhost:8000/healthz     # {"status":"ok"}
curl localhost:8000/readyz      # {"status":"ready"} — this one touches the database
open localhost:8000/ui          # operator console — no key to enter, the URL is enough
open localhost:8000/docs        # interactive API, non-production environments only

docker compose run --rm api pytest -q           # → 165 passed

# reachable from a phone on the same Wi-Fi, for real-device testing (see docs/ios.md)
docker compose -f docker-compose.yml -f docker-compose.device.yml up -d api
docker compose logs -f api
docker compose down             # add -v to drop the database volume too
```

One ordering trap: `pytest` **empties the compose database**. The Postgres integration fixture builds
its schema by running the migration and tears it down with `alembic downgrade base`, which is what
makes it a test of the migration rather than of the models. Run the suite before you seed, and if you
run it afterwards, `docker compose restart api` re-migrates.

`alembic upgrade head` needs no separate step: the `api` container runs it before uvicorn, in the
same image that will serve traffic, so the schema a request meets is the one that image was built
against.

### Sending a request end to end

With compose's development settings (`TG_DEV_SHARED_INGEST_KEY=dev-shared-ingest-key`):

```bash
HDRS=$(docker compose run --rm -T -v "$PWD/shared:/shared:ro" api \
  python -m app.cli sign --secret dev-shared-ingest-key \
  --body /shared/test-vectors/payload-example.json \
  --installation-id 8f14e45f-ea16-4c2b-9c1a-5d7f0a3b6e21 | tail -1)

eval curl -X POST localhost:8000/v1/results $HDRS \
  -H "'Content-Type: application/json'" \
  --data-binary @shared/test-vectors/payload-example.json
# → 202 {"status":"accepted","receivedAt":"..."}

curl localhost:8000/v1/users/user_123      # reads need no credential
# → the user, its installations and its per-classification counts
```

Compose is a **development** configuration: it sets `TG_REQUIRE_HTTPS=false`,
`TG_ENVIRONMENT=development` and a shared dev ingest key. None of those can be carried into
production by accident — `TG_ENVIRONMENT` defaults to `production`, and a shared ingest key together
with `environment=production` makes the app refuse to boot rather than start in a weakened state.

## The operator console

`GET /ui` — a browser view of the endpoints below, reading only apart from the two erasures
described further down. Three static files (`app/static/`), no build step, no dependencies, served by
the same app they read from.

It answers four questions and deliberately no more: how many gestures, how many looked human, how
many looked like automation, and which device each came from. So there is one row of fleet totals,
one list of devices, and — on a device — one row per session. The API carries far more per analysis
(five signal values, confidence, clock skew, privacy mode) and all of it is at `/docs`; a console with
thirty columns is one nobody reads at all, and the earlier version of this page had grown a
histogram, score bars, signal chips and a mix bar that no operator was using.

It lists **devices**, not users, because behavior does not always have a person attached. A logged-out
app keeps reporting with no user id, so it cannot appear in a user list at all; an empty user list
beside a busy fleet is the normal picture of an app nobody has signed into, and it reads as "reporting
stopped". One list of installs, with the row marked `logged out`, removes both the second panel and
the filter that used to be needed to see it.

**Gestures is a maximum, not a sum.** Every report re-states the SDK's whole in-memory gesture window,
so adding `gestureCount` across reports counts the same tap once per report — a total that climbs
while the phone lies on a desk. The number shown is the largest window a session was ever seen
holding, and those add up across sessions because a rotation clears the window. It therefore stops
rising at `maxGestureHistory` (100 by default), which the tile says on hover.
`test_gestures_are_counted_per_session_not_per_report` pins the arithmetic.

Two values in this console are routinely misread as accusations, so the detail view spells both out:
`UNKNOWN` means *undecided* and not *suspicious*, and an emulator is neutral context carrying weight
0.0 (§50), badged in blue rather than in the alarm colour. The view opens with the verdict in a
sentence (`4 of 8 analyses looked like a real person, and none looked like automation`) rather than
with bare counts. Neither the automation score nor the confidence is drawn at all — as bars they read
identically, and a high confidence is *reassuring*. Timestamps show as "4 min ago" with the absolute
time in the tooltip.

One row per session means one row per visit, which is a *host* decision, not an SDK one: the SDK
rotates a session on a cold start and after an idle gap longer than `sessionTimeoutMinutes` (30), so
an app that wants "closing it ends the visit" calls `resetSession()` when it returns to the
foreground. The iOS integration in this tree does exactly that.

```bash
# fill a local database with a plausible fleet first, so there is something to look at
docker compose run --rm api python tools/seed_demo.py --url http://api:8000
open localhost:8000/ui          # nothing to type — it loads as soon as it opens
```

`seed_demo.py` is a development tool, outside the `app` package: 8 installations across 6 users,
including the cases that are easy to get wrong — an accessibility user scoring 0.55–0.74 that comes
out `UNKNOWN` and never `AUTOMATION` (§49), an emulator classified `HUMAN` (§50), a fast human just
under the threshold, and one installation reporting anonymously. It signs with the shared dev ingest
key, which cannot exist in production, and refuses a non-localhost target.

What the console deliberately is not:

- **Not a second way in.** It holds no server-side session, sets no cookie, and asks for no
  credential — because the endpoints behind it have none either. Opening the URL is the whole
  interaction, and the page can do exactly what a `curl` against the same address can do, no more.
  **That is the exposure to be clear about: whoever can reach this port can read every user's
  behavioral history, erase users and erase devices.** Reachability is the access control here, the
  same trade self-enrollment makes; bind it to a network you trust or put a proxy in front of it.
- **Not able to write, except to erase.** Two non-GETs, both deletes, both on a device's own page and
  never on a list row: `DELETE /v1/installations/{id}` clears one install's history and its device
  row, and `DELETE /v1/users/{id}` is the cascading erasure for a subject-access request, reaching
  every device that person signed into. Each button stays inert until the id is typed out — erasure is
  irreversible, so the gate is a value that has to be reproduced rather than a dialog dismissed by
  reflex; `python -m app.cli` still does the same job. The two exist separately because they are
  different operations: a logged-out install has no user id to delete by, so without the device one
  there was no way to clear a test device or a stale demo row short of a database session. Nothing
  else is writable: no configuration, no threshold, no re-classification, no ingest. With no
  credential in front of them, that typed-id gate is the only thing between a mis-click and an
  erasure — another reason the port matters more than the page.
- **Erasing a device does not re-open its enrollment.** `installation_keys` has no foreign key to
  `installations`, so the ingest key survives the erasure and a second
  `POST /v1/installations/{id}/enroll` still answers `409`. Data deletion must not become a way
  around revocation. The visible consequence, which the form states out loud: an app that is still
  installed reports again within seconds and comes back as a device with no history.
- **Clearing everything is an operator command, not a button.** `python -m app.cli purge
  --retention-days 0` applies the retention window with no window, which is the honest way to empty a
  demo database. A "delete all" control on a page with no credential is not a feature.
- **Served in every environment.** There is no flag for this any more: with no credential to
  withhold, withholding the page would hide a view, not an access. The decision that matters is who
  can reach the port.

It shows no coordinates, no pressure samples and no gesture paths, because there are none to show —
the ingest schema has no field that can carry one.

## Operating it

```bash
# provision an installation's ingest key — this is the value the host app's own authenticated
# backend hands to the SDK's transport at runtime. It never ships in the artifact (§95).
python -m app.cli issue-key <installation-uuid>     # prints the key once
python -m app.cli revoke-key <installation-uuid>

# apply the retention window once (the recommended home for this is cron, not the app process)
python -m app.cli purge [--retention-days N]

# sign a request by hand, for testing an endpoint with curl. Needs no database.
HDRS=$(python -m app.cli sign --secret <hex> --body payload.json --installation-id <uuid>)
eval curl -X POST localhost:8000/v1/results $HDRS -H 'Content-Type: application/json' \
     --data-binary @payload.json
```

`sign` prints all four headers on one line precisely so that both uses work: pasting it into a curl
command, and capturing it in a shell variable, where embedded newlines would each be read as a
separate word.

### Provisioning a key at runtime

The CLI is fine for a test device and useless for a fleet: an app installed by a hundred thousand
people cannot have an operator type a command per installation. So the same operation is also an
endpoint, guarded by a **third credential** that exists only for this:

```bash
# the host's backend, server-to-server, after it has authenticated the user's session itself
curl -X POST https://tg.example.com/v1/installations/<installation-uuid>/key \
     -H "X-TG-Provisioning-Key: $TG_PROVISIONING_API_KEYS"
# → 201 {"installationId":"…","secret":"…","issuedAt":"…","rotated":false}

curl -X DELETE https://tg.example.com/v1/installations/<installation-uuid>/key \
     -H "X-TG-Provisioning-Key: $TG_PROVISIONING_API_KEYS"
# → 200 {"installationId":"…","revokedAt":"…"}
```

The flow it completes:

```
app  ──"here is my installationId, and my session cookie"──▶  the integrator's own backend
                                                                        │  (authenticates the user;
                                                                        │   this is the step only it
                                                                        │   can perform)
                                                                        ▼
                                              POST /v1/installations/{id}/key + provisioning key
                                                                        │
app  ◀──────────────── the minted secret, for this one installation ────┘
```

Three rules that the code enforces rather than documents:

- **The provisioning key never goes into a mobile app.** Whoever holds it can mint a key for *any*
  installation id, which is the whole fleet. It belongs in the integrator's server environment only.
  `TG_PROVISIONING_API_KEYS` and `TG_DEV_SHARED_INGEST_KEY` must be distinct values; reusing one
  collapses the privilege separation and the app refuses to boot.
- **There is no read-back.** No `GET` route anywhere returns a stored key — a test asserts this
  against the live route table. Recovery from a lost key is rotation, not retrieval, so neither a
  leaked provisioning credential nor read access can be turned into someone else's signing key.
- **Every call mints a fresh secret and invalidates the previous one** (`rotated: true` says so).
  The device notices via a `401` on its next report and re-fetches; there is no grace window, because
  two live keys for one installation is exactly the state a stolen key wants to be in.

Leave `TG_PROVISIONING_API_KEYS` unset and the endpoints answer `503` with a pointer to the CLI. That
is the right default: a deployment that provisions by hand should not expose the route at all.

### Self-enrollment, when the base URL has to be enough

Not every integration has a backend to do the vouching, and the one above cannot work without it.
`TG_SELF_ENROLLMENT_ENABLED=true` opens a second door where the app asks the collector directly:

```bash
# the app itself, with no credential of any kind
curl -X POST https://tg.example.com/v1/installations/<installation-uuid>/enroll
# → 201 {"installationId":"…","secret":"…","issuedAt":"…"}
# → 409 on the second attempt for the same id, forever
# → 503 when TG_SELF_ENROLLMENT_ENABLED is not set
```

The client-side configuration is then one URL and nothing else — no secret in the bundle, no
credential to rotate, no endpoint of your own to deploy first.

**What it gives up, stated once and plainly:** an unauthenticated endpoint cannot tell your app from
anyone else who can reach the address. An ingest signature therefore stops proving "this report came
from a client we issued a key to" and proves only "this came from something that enrolled". Someone
can invent installation ids, enroll them and submit plausible telemetry, bounded by the per-IP rate
limit. What survives is worth keeping: bodies cannot be tampered with in flight, requests cannot be
replayed, each installation is a separately revocable identity, and the classification was never the
sole authority for a decision in the first place. If you have a backend, use the provisioning endpoint
instead — the two are alternatives, not layers.

Enrollment is **once per installation**, including an id whose key was revoked. That is deliberate: if
a revoked installation could re-enroll, `DELETE …/key` would buy an operator seconds, and revocation
is the only lever they have. The consequence for a URL-only app is that a revoked or rotated
installation stops reporting for good rather than being quietly re-admitted; it comes back as a new
installation on reinstall. The refusal never returns the live key — there is still no read-back
anywhere.

Every boot with this on logs a warning naming the trade-off, because it is otherwise invisible from
the outside until someone notices installations nobody shipped.

## Responsibilities

1. Ingest aggregate classification results, idempotently.
2. Maintain the user → installation → session → result hierarchy.
3. Serve read-only aggregates for a risk engine or an analyst.
4. Reject forged, replayed and abusive traffic.

It is explicitly **not** a risk engine. It supplies the aggregates a risk engine consumes; the
business decision stays with the integrator, since only they know what a `0.73` should cost.

Nor is it an admin panel. V1 was scoped as "read-only endpoints, no UI"; the console at `/ui` was
added afterwards and stayed close to that scope deliberately — it reads those endpoints, plus the one
erasure call, and cannot configure or decide anything. Nothing an operator can do in a browser here
is a thing the endpoints could not already do with a `curl` and the same key.

## Stack

FastAPI · Pydantic v2 (strict) · SQLAlchemy 2.0 · Alembic · PostgreSQL · pytest · Docker Compose.
Python 3.12 inside the container (the host's system Python is 3.9, so the container is the
supported runtime).

## Data model

```
users ──1:N── installations ──1:N── sessions ──1:N── analysis_results
```

### `users`

| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` PK | internal surrogate |
| `external_user_id` | `text` UNIQUE | the host's opaque `userId`; never an email/phone/name |
| `first_seen_at` | `timestamptz` | server clock |
| `last_seen_at` | `timestamptz` | server clock |

Created on first ingest that carries a non-null `userId`. Anonymous traffic creates no row.

### `installations`

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | the SDK's `installationId`, used directly as the key |
| `user_id` | `bigint` FK NULL | null while anonymous |
| `device_model` | `text` | |
| `device_manufacturer` | `text` | |
| `os_name`, `os_version` | `text` | |
| `screen_width`, `screen_height`, `screen_density` | `int` / `numeric` NULL | |
| `is_emulator` | `boolean` NULL | context, never risk |
| `sdk_version` | `text` | |
| `first_seen_at`, `last_seen_at` | `timestamptz` | |

Device columns are last-write-wins on ingest — an OS upgrade should update, not fork the row. The
allowed set matches the `deviceInfo` whitelist in `result.schema.json`; there is no column for any
identifier from the forbidden list in `docs/privacy.md`, so a well-meaning future `ALTER TABLE`
would have to be a conscious act.

### `sessions`

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | the SDK's `sessionId` |
| `installation_id` | `uuid` FK | |
| `user_id` | `bigint` FK NULL | resolved at ingest |
| `started_at_client` | `timestamptz` NULL | untrusted |
| `first_received_at`, `last_received_at` | `timestamptz` | server clock |
| `latest_classification` | `enum` | denormalized for cheap listing |
| `latest_automation_score` | `numeric(4,3)` | |
| `latest_confidence` | `numeric(4,3)` | |
| `result_count` | `int` | |
| `context` | `text` NULL | |

### `analysis_results`

| Column | Type | Notes |
|---|---|---|
| `id` | `bigint` PK | |
| `session_id` | `uuid` FK | |
| `installation_id` | `uuid` FK | denormalized for query paths that skip sessions |
| `user_id` | `bigint` FK NULL | |
| `classification` | `enum('HUMAN','AUTOMATION','UNKNOWN')` | |
| `classification_reason` | `text` | |
| `automation_score` | `numeric(4,3)` | |
| `confidence` | `numeric(4,3)` | |
| `gesture_count` | `int` | |
| `signals` | `jsonb` NULL | `BALANCED` mode only; five risk values + availability |
| `gesture_type_counts` | `jsonb` NULL | `BALANCED` mode only |
| `context_flags` | `jsonb` NULL | `isEmulator`, `accessibilityActive`, capability flags |
| `privacy_mode` | `text` | |
| `spec_version`, `model_version` | `int` / `text` | so a recalibration is attributable |
| `action` | `text` NULL | e.g. `PAYMENT_CONFIRM` |
| `client_timestamp` | `timestamptz` | untrusted, stored as reported |
| `received_at` | `timestamptz NOT NULL` | **server clock, always stored separately** |
| `idempotency_key` | `text` UNIQUE NULL | |
| `body_sha256` | `text` NULL | SHA-256 of the accepted body, so a repeat of an idempotency key carrying a *different* payload can be answered with 409 instead of being silently swallowed |

`client_timestamp` and `received_at` are kept as distinct columns and never reconciled. Client
clocks are wrong — by accident (timezone, drift) and on purpose (an attacker backdating events to
land outside a replay window). All analytics use `received_at`; `client_timestamp` is retained only
so that a large skew is itself visible as a signal.

Indexes: `analysis_results(installation_id, received_at DESC)`,
`analysis_results(user_id, received_at DESC)`, `sessions(installation_id, last_received_at DESC)`,
`analysis_results(classification, received_at DESC)`.

### Anonymous → identified linking

An installation may report anonymously, then report with a `userId` after login. On the first
ingest carrying a `userId`, `installations.user_id` is set, and **future** sessions are attributed
to that user. Historical anonymous rows are **not** retroactively relabelled by default.

That is a policy decision, exposed as configuration (`RETROACTIVE_USER_LINKING`, default off)
rather than done silently — retroactively attributing pre-login behavior to a named user is a
privacy judgement the integrator must make deliberately, not a database convenience.

**Who is signed in is decided by the newest report, not the last one to arrive.** A login or a logout
overlaps in flight with the gesture report that the tap itself produced, and those are two separate
requests written by two separate threads — nothing orders them. Whichever landed second used to win,
so half the time a device that had just logged out went back to being listed under the person who left
it, and stayed there until some later report happened to correct it. So a report older than the newest
one already recorded for that installation (by `clientTimestamp`, the only clock that saw both being
made) is still stored, and still attributed to the user it named, but does not move
`installations.user_id`. The client clock is believed for nothing else and cannot pin attribution
indefinitely: once the device has been quiet for longer than five minutes, the next report wins
regardless of what its clock claims.

## API

Base path `/v1`. HTTPS only; the app rejects `http` when `REQUIRE_HTTPS=true` (default).

### `POST /v1/results`

Body: `shared/schemas/telemetry.schema.json`. Aggregate only.

Headers:

| Header | Required | Purpose |
|---|---|---|
| `X-TG-Installation` | yes | must equal the body's `installationId` |
| `X-TG-Timestamp` | yes | epoch ms; must be within `REPLAY_WINDOW_SECONDS` (default 300) of server time |
| `X-TG-Nonce` | yes | random; rejected if already seen |
| `X-TG-Signature` | yes | `HMAC-SHA256(key, timestamp + "." + nonce + "." + sha256(body))`, hex |
| `Idempotency-Key` | no | safe retry on network failure |

Responses: `202` accepted · `400` schema violation · `401` bad signature · `409`
duplicate nonce or idempotency key with a differing body · `413` oversize · `429` rate limited.

The response body carries no risk assessment back to the client. Telling a client "you were
detected" hands the attacker a free oracle to tune against.

### Read endpoints

| Endpoint | Returns |
|---|---|
| `GET /v1/users?classification=&since=&limit=&cursor=` | paginated users with counts per classification |
| `GET /v1/users/{external_user_id}` | user summary + installations (every device seen, including ones since logged out of, which read back with `userId: null`) + recent sessions |
| `GET /v1/installations?identity=&classification=&since=&limit=&cursor=` | paginated installations with counts; `identity=anonymous` isolates logged-out installs |
| `GET /v1/installations/{installation_id}` | device whitelist, sessions, score history |
| `GET /v1/sessions/{session_id}` | session detail + its results |
| `GET /v1/stats/summary?since=` | classification distribution, automation rate, score histogram |
| `DELETE /v1/users/{external_user_id}` | cascading erasure (GDPR/KVKK): results and sessions deleted, installations detached |
| `DELETE /v1/installations/{installation_id}` | erase one install's history and its device row; its ingest key is **kept**, so enrollment does not re-open |
| `GET /healthz`, `GET /readyz` | liveness / readiness |
| `GET /ui` | the operator console above — a client of these endpoints, not one of them |

A logged-out app is only visible through the installation list. `clearUser()` rotates the session
and drops the user id; the SDK keeps analysing and keeps reporting, so the results land on the
installation with `userId: null` and cannot appear under any user. `GET /v1/users` being empty
therefore means "nobody is signed in", not "nothing is arriving" — `GET /v1/installations` is where
that traffic shows, and it is the one list the console draws.

Read endpoints take **no credential at all** — including both deletes. Anything that can reach the
address can read every user's behavioral history and erase a user or a device; see the console section
above for why, and for what to do about it (bind the port, or front it with a proxy).

### Provisioning endpoints

| Endpoint | Returns |
|---|---|
| `POST /v1/installations/{installation_id}/key` | `201` a freshly minted ingest secret, shown once |
| `DELETE /v1/installations/{installation_id}/key` | `200` the revocation timestamp; idempotent |
| `POST /v1/installations/{installation_id}/enroll` | `201` the same, once per installation, with no credential |

The first two require `X-TG-Provisioning-Key`, which is not the ingest credential: an extracted
client key cannot mint a signing key for someone else's installation. See "Provisioning a key at
runtime" above for the flow and the rules.

`/enroll` takes no credential and is closed unless `TG_SELF_ENROLLMENT_ENABLED=true`, when it answers
`503`. It is for integrations whose only configuration is a base URL — read "Self-enrollment, when the
base URL has to be enough" above before turning it on, because it changes what an ingest signature
proves.

## Security

Per requirement, **no server secret is hardcoded in the SDK**, and client-side secrets are assumed
extractable. So:

- The HMAC key is **per-installation** and handed to the SDK's transport at runtime — either by the
  host app's own authenticated backend session, or by the app enrolling itself if the deployment has
  opted into that. Either way it is not in the artifact, not in `strings`, not in the APK/IPA.
  Self-enrollment keeps the key out of the bundle but does not authenticate the client; the section
  above says exactly what that costs.
- A compromised key therefore forges one installation's telemetry, not the fleet's — and it can be
  revoked for that installation alone.
- Two credentials, two privileges, and no overlap: **ingest** signs one installation's reports,
  **provisioning** mints ingest keys. `Settings` refuses to start if they share a value, because a
  single shared string would silently grant an extracted client key the power to mint keys for the
  fleet. Reads have no credential — a deliberate choice, stated in full above.
- Replay protection: `timestamp` window + `nonce` uniqueness table with TTL eviction.
- Rate limiting per installation and per IP, with a burst allowance; `429` with `Retry-After`.
- Strict Pydantic models with `extra="forbid"`, mirroring `additionalProperties: false`. Unknown
  fields are an error, not a silent pass — otherwise the schema's privacy guarantees are advisory.
- Request body size cap; `signals`/`jsonb` fields validated against the enum-constrained shape
  rather than accepted as free-form JSON.
- Structured logs never contain the request body.

### Threat: forged `HUMAN` reports

A patched client can send `HUMAN` forever, and no server-side check on a single payload can prove
otherwise. What the server *can* do is look at distributions over time, which the client cannot
forge convincingly:

- an installation reporting only `HUMAN` with implausibly uniform `confidence`
- an installation that reported normally and then stopped (absence is a signal)
- `gestureCount` distributions with no tail
- a `spec_version`/`sdk_version` that no legitimate release ever emitted

These are surfaced by the read endpoints as inputs to the integrator's risk engine. The backend
does not act on them itself.

## Retention

`RETENTION_DAYS` (default 90) with a periodic purge of `analysis_results` and orphaned sessions.
Users and installations are retained until explicitly deleted, since they are a random UUID and an
opaque host-supplied id.

## Testing

pytest, per §93 of the requirements: one user with many installations; one installation with many
sessions; anonymous installation, then login; mixed automation/human history; user
re-association; replay rejected (stale timestamp, reused nonce); rate limit enforced; schema
violation rejected; idempotent re-POST; cascading delete. Fast suite on SQLite, integration suite
on Postgres via Compose.

```bash
docker compose up -d db
docker compose run --rm api pytest -q
```

The Postgres-only tests in `tests/test_postgres.py` (the migration applies, `alembic check` finds
no drift, `jsonb` round-trips, the DESC indexes and CHECK constraints are real SQL) skip themselves
unless `TG_TEST_DATABASE_URL` points at a reachable Postgres, which Compose sets. Without Docker,
point it at any Postgres you have; a self-contained option is the pip-provided server:

```bash
pip install pgserver psycopg2-binary          # wheels up to cp312, so use a 3.12 interpreter
python - <<'EOF'
import os, pgserver, pytest
server = pgserver.get_server("/tmp/tg-pgdata")          # binaries included, no service to install
if "touchguard" not in server.psql("select datname from pg_database"):
    server.psql("create database touchguard")
os.environ["TG_TEST_DATABASE_URL"] = os.environ["TG_DATABASE_URL"] = server.get_uri("touchguard")
raise SystemExit(pytest.main(["-q"]))                   # in-process: the server dies with it
EOF
```
