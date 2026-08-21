# Backend

The optional reference backend. It answers the product
question — *which user, on which installation, on which device, in which session, behaved like a
human or like automation?* — by storing aggregates only.

The backend is **optional**. The SDK is local-first and fully functional with no network.

It is implemented and tested: 141 pytest tests, green on SQLite (the fast suite) and against real
PostgreSQL 16 (the migration, index and `jsonb` suite). Every design statement below describes code
in `backend/`, not an intention. Its security properties are itemised with their evidence in
[`hardening.md`](hardening.md).

## Running it

```bash
docker compose up -d api        # starts db, waits for pg_isready, migrates, then serves :8000
curl localhost:8000/healthz     # {"status":"ok"}
curl localhost:8000/readyz      # {"status":"ready"} — this one touches the database
open localhost:8000/ui          # operator console, non-production environments only
open localhost:8000/docs        # interactive API, non-production environments only

docker compose run --rm api pytest -q           # → 141 passed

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

curl -H 'X-TG-Operator-Key: dev-operator-key' localhost:8000/v1/users/user_123
# → the user, its installations and its per-classification counts
```

Compose is a **development** configuration: it sets `TG_REQUIRE_HTTPS=false`,
`TG_ENVIRONMENT=development` and a shared dev ingest key. None of those can be carried into
production by accident — `TG_ENVIRONMENT` defaults to `production`, and a shared ingest key together
with `environment=production` makes the app refuse to boot rather than start in a weakened state.

## The operator console

`GET /ui` — a browser view of the endpoints below, reading only apart from the one erasure call
described further down: fleet totals, the automation-score histogram, a paginated user list, and
drill-down from a user to its devices, sessions and individual analyses. Three static files
(`app/static/`), no build step, no dependencies, served by the same app they read from.

A detail view is written for someone who does not already know the model. It opens with the verdict
in a sentence (`4 of 8 analyses looked like a real person, and none looked like automation`) rather
than with six bare counts, spells out that `UNKNOWN` means *undecided* and not *suspicious*, labels
an emulator as neutral context rather than in the alarm colour (§50), and puts each of the five
signals behind a one-line explanation of what it measures. Scores render as a bar plus the number —
the bar only turns red for an automation score, never for a confidence, because a high confidence is
reassuring and colouring it like a finding would say the opposite. UUIDs are shortened to their
first eight characters with the full value on hover, and timestamps show as "4 min ago" with the
absolute time in the tooltip.

```bash
# fill a local database with a plausible fleet first, so there is something to look at
docker compose run --rm api python tools/seed_demo.py --url http://api:8000
open localhost:8000/ui          # paste the operator key (compose sets `dev-operator-key`)
```

`seed_demo.py` is a development tool, outside the `app` package: 8 installations across 6 users,
including the cases that are easy to get wrong — an accessibility user scoring 0.55–0.74 that comes
out `UNKNOWN` and never `AUTOMATION` (§49), an emulator classified `HUMAN` (§50), a fast human just
under the threshold, and one installation reporting anonymously. It signs with the shared dev ingest
key, which cannot exist in production, and refuses a non-localhost target.

What the console deliberately is not:

- **Not a second way in.** It holds no server-side session and sets no cookie. The operator key is
  typed into the page, kept in `sessionStorage` (gone when the tab closes), and sent as
  `X-TG-Operator-Key` on every request — the same credential a `curl` uses. Serving the page grants
  nothing: `GET /ui` needs no credential, and the first request it makes still answers 401 without
  one.
- **Not able to write, except to erase.** The one non-GET it can issue is
  `DELETE /v1/users/{id}` — cascading erasure, for a deletion request. It sits on that user's own
  page, never on a list row, and the button stays inert until the operator types the
  `externalUserId` out. Erasure is irreversible, so the gate is a value that has to be reproduced
  rather than a dialog dismissed by reflex; `python -m app.cli` still does the same job. Nothing
  else is writable: no configuration, no threshold, no re-classification, no ingest.
- **Not on in production by default.** Same posture as `/docs`: served outside production, and in
  production only with `TG_OPERATOR_UI_IN_PRODUCTION=true`, because exposing a browser page onto
  behavioral history is a deployment decision (who can reach the port, is it behind SSO).

It shows no coordinates, no pressure samples and no gesture paths, because there are none to show —
the ingest schema has no field that can carry one. `pressureCapable: false` appears as the flag
`no pressure`, which is a capability, not a measurement, and is never a risk input on its own (§31).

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
  `TG_PROVISIONING_API_KEYS`, `TG_OPERATOR_API_KEYS` and `TG_DEV_SHARED_INGEST_KEY` must be three
  distinct values; reusing one collapses the privilege separation and the app refuses to boot.
- **There is no read-back.** No `GET` route anywhere returns a stored key — a test asserts this
  against the live route table. Recovery from a lost key is rotation, not retrieval, so a leaked
  operator or provisioning credential cannot be turned into someone else's signing key.
- **Every call mints a fresh secret and invalidates the previous one** (`rotated: true` says so).
  The device notices via a `401` on its next report and re-fetches; there is no grace window, because
  two live keys for one installation is exactly the state a stolen key wants to be in.

Leave `TG_PROVISIONING_API_KEYS` unset and the endpoints answer `503` with a pointer to the CLI. That
is the right default: a deployment that provisions by hand should not expose the route at all.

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
| `GET /v1/users/{external_user_id}` | user summary + installations + recent sessions |
| `GET /v1/installations/{installation_id}` | device whitelist, sessions, score history |
| `GET /v1/sessions/{session_id}` | session detail + its results |
| `GET /v1/stats/summary?since=` | classification distribution, automation rate, score histogram |
| `DELETE /v1/users/{external_user_id}` | cascading erasure (GDPR/KVKK) |
| `GET /healthz`, `GET /readyz` | liveness / readiness |
| `GET /ui` | the operator console above — a client of these endpoints, not one of them |

Read endpoints use a separate operator credential from the ingest credential. An extracted client
key must not be able to read anyone's history.

### Provisioning endpoints

| Endpoint | Returns |
|---|---|
| `POST /v1/installations/{installation_id}/key` | `201` a freshly minted ingest secret, shown once |
| `DELETE /v1/installations/{installation_id}/key` | `200` the revocation timestamp; idempotent |

Both require `X-TG-Provisioning-Key`, which is neither the ingest nor the operator credential: an
operator key can read history but cannot mint a signing key, and the provisioning key can mint one
but cannot read a single result. See "Provisioning a key at runtime" above for the flow and the rules.

## Security

Per requirement, **no server secret is hardcoded in the SDK**, and client-side secrets are assumed
extractable. So:

- The HMAC key is **per-installation** and provisioned by the host app's own authenticated backend
  session, then handed to the SDK's transport at runtime. It is not in the artifact, not in
  `strings`, not in the APK/IPA.
- A compromised key therefore forges one installation's telemetry, not the fleet's — and it can be
  revoked for that installation alone.
- Three credentials, three privileges, and no overlap: **ingest** signs one installation's reports,
  **operator** reads aggregates, **provisioning** mints ingest keys. `Settings` refuses to start if any
  two of them share a value, because a single shared string would silently grant an extracted client
  key the power to read the fleet's history or mint keys for it.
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
