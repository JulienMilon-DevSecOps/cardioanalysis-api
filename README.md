# cardioanalysis-api

[![Pipeline](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/badges/main/pipeline.svg)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/-/pipelines?ref=main)
[![Coverage](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/badges/main/coverage.svg)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/-/pipelines?ref=main)
[![Latest release](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/-/badges/release.svg)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/-/releases)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api/-/blob/main/LICENCE)

REST API exposing the [cardiolab](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/cardiolab) HRV analysis toolkit as an HTTP service.

Built with **FastAPI** and **Python 3.13**. Designed as a thin routing and validation layer on top of cardiolab — all scientific computation stays in the library.

## Requirements

- Python 3.13+
- A Keycloak realm (accounts, login, RS256 access tokens) and a PostgreSQL database
- cardiolab >= 0.3.0

## Installation

Dependencies are managed with [uv](https://docs.astral.sh/uv/) (version `0.13.6`, same as the CI). uv installs Python 3.13 itself if needed (`.python-version`).

```bash
# Development: creates .venv with runtime dependencies + the "dev" group
# (pytest, pytest-cov, httpx2, ruff), exactly as pinned in uv.lock
uv sync

# Runtime only (no dev tools), as in the Docker image
uv sync --no-dev
```

Dependencies are declared in `pyproject.toml` (`[project].dependencies`, `[project.optional-dependencies]` for extras, `[dependency-groups]` for dev tools) and pinned in `uv.lock`, which is committed. Never edit `uv.lock` by hand: use `uv add`, `uv remove` or `uv lock`.


## Configuration

The application is configured through environment variables. Locally, they are read from a `.env` file at the project root (never committed):

```bash
cp .env.example .env
```

| Variable | Description | Example |
|----------|-------------|---------|
| `DB_HOST` | PostgreSQL host of the application database | `localhost` |
| `DB_PORT` | PostgreSQL port | `5432` |
| `DB_NAME` | Database name | `cardioanalysis_database` |
| `DB_USER` | Database user | `user` |
| `DB_PASSWORD` | Database password | — |
| `DB_SCHEMA` | Application schema: API tables and migration tracking (see [Database migrations](#database-migrations)). Default: `cardioanalysis` | `cardioanalysis` |
| `KEYCLOAK_ISSUER` | URL of the Keycloak realm, exactly as in the tokens' `iss` claim. The public keys are read from `{issuer}/protocol/openid-connect/certs`. Empty → protected routes answer `503` | `https://auth.example.com/realms/cardioanalysis` |
| `KEYCLOAK_AUDIENCE` | Audience the access tokens must carry. Default: `cardioanalysis-api` | `cardioanalysis-api` |
| `KEYCLOAK_ADMIN_CLIENT_ID`, `KEYCLOAK_ADMIN_CLIENT_SECRET` | Service-account client of the API (`client_credentials`, `manage-users` role only), used for the [first call](#accounts-and-first-administrator), [account deletion](#account-deletion) and ending sessions on suspension. The secret is never logged nor returned. Empty secret → these operations answer `503 auth_admin_unavailable`. Default client id: `cardioanalysis-admin` | `cardioanalysis-admin`, — |
| `DB_HOST_TEST`, `DB_PORT_TEST`, `DB_NAME_TEST`, `DB_USER_TEST`, `DB_PASSWORD_TEST`, `DB_SCHEMA_TEST` | Test database for integration tests (see [Development](#development)) | `localhost`, `5432`… |
| `ENV_FILE` | Alternative env file to load instead of `.env` | `.env.nas` |
| `IDENTITY_DIR`, `IDENTITY_ENV_FILE` | Local Postgres + Keycloak stack started by `tests/conftest.py` (folder relative to the project root, env file relative to that folder). Defaults: `../cardioanalysis-supabase-local-nas/identity`, `.env` | — |

### Authentication (Keycloak)

Accounts, login, password policy, brute-force protection and e-mail verification are handled by a Keycloak realm. The API never sees a password: it only verifies the **RS256 access tokens** issued by the realm. Verification is local: the realm's public keys are fetched once from its JWKS endpoint and cached, then refreshed automatically when Keycloak rotates its keys. Checked on every request: algorithm (RS256 only), signature, issuer, audience, token type (access token, not ID or refresh token) and expiry.

The API's data lives in a standard PostgreSQL database (schema `cardioanalysis`, shared with cardiolab).

The application version (`/health`, OpenAPI docs) is not configured: it comes from `version` in `pyproject.toml`.

## Running

```bash
uvicorn app.main:app --reload
```

The API will be available at `http://localhost:8000` — interactive documentation at `http://localhost:8000/docs`.
To point at another backend (e.g. the NAS): `ENV_FILE=.env.nas uvicorn app.main:app --reload`.

### With Docker

The image is built, scanned and published by the GitLab CI pipeline on `V-x.y.z` tags (`registry.gitlab.com/project-jmilon-devsecops/cardioanalysis/cardioanalysis-api:<version>`). To build and run it locally:

```bash
docker build -t cardioanalysis-api .
# docker run --env-file does not strip quotes: use an env file without quotes around values
docker run --rm -p 8080:8000 --env-file .env.docker cardioanalysis-api
```

The image runs as a non-root user and exposes a `HEALTHCHECK` on `/health`. No `.env` file is embedded in the image (see `.dockerignore`).

### Database migrations

The API's own tables are versioned by the SQL files of [`app/migrations/`](app/migrations/) (`A<nnn>__<description>.sql`, rules in its README). cardiolab's tables are not part of them: cardiolab applies its own migrations. Apply the pending ones before starting a new version:

```bash
uv run python -m app.migrate               # application migrations, with DB_USER
uv run python -m app.migrate --status      # applied / pending, changes nothing
ENV_FILE=.env.admin uv run python -m app.migrate --privileged   # administrator role
```

* Each migration runs in its own transaction; a failing one is rolled back and the command exits with code 1.
* A migration that touches the `auth` schema (trigger on `auth.users`, signup hook) is **privileged** (`.privileged.sql`): it is applied only with `--privileged`, by an administrator role, never by the application role. A run stops at the first migration of the other kind, so the order is always kept.
* Applied migrations are recorded, with a checksum, in `<DB_SCHEMA>.api_schema_migrations`; editing an applied migration stops the next run.
* `--all` applies both kinds with a single role: for disposable databases only (the CI uses it before the tests).

With Docker: `docker run --rm --env-file .env.docker cardioanalysis-api python -m app.migrate`.

### Accounts and first administrator

Each Keycloak user needs an application account (table `accounts`, migration `A001`): it holds the beta status (`pending`, `approved`, `rejected`, `suspended`), the role (`user`, `admin`) and the display name.

**First call**: the account is created the first time a user calls a protected route. The API then asks Keycloak once, through its service account, whether the user still exists, is enabled and has verified their email:

* yes → a `pending` user account is created, named after the Keycloak first name (`given_name`, whitespace normalised, 50 characters at most; `Utilisateur` if empty), and recorded in the journal (`account.create`, source `first_login`, actor = the user). Two simultaneous first calls create a single account;
* user deleted or disabled → `403 account_missing`, nothing is created (a token issued before a deletion cannot bring the account back);
* email not verified → `403 email_not_verified`;
* Keycloak's admin API unreachable or not configured → `503 auth_admin_unavailable`.

The email is never copied into the database. Later calls only read the `accounts` row: Keycloak is not called again.

No API route can grant the admin role: the first administrator of an environment is created with a command, by someone who already has access to the database (same `DB_*` settings as the API):

```bash
uv run python -m app.accounts create <user_id> --display-name <name> --status approved --role admin
uv run python -m app.accounts set-role <user_id> admin|user
uv run python -m app.accounts list [--status pending]
```

`<user_id>` is the Keycloak user id (the `sub` claim of the access token). `create` defaults to a `pending` user account. `create` and `set-role` are recorded in the administration journal (no actor, source `cli`). Status changes go through the [administration API](#administration).


## Project structure

```
cardioanalysis-api/
├── app/                     # Main Python package
│   ├── main.py              # FastAPI app, router registration (/v1 prefix)
│   ├── config.py            # Settings loaded from environment variables / .env
│   ├── migrate.py           # Command line: python -m app.migrate
│   ├── accounts.py          # Command line: python -m app.accounts (first admin)
│   ├── migrations/          # SQL migrations of the API's tables (A<nnn>__*.sql)
│   ├── auth/                # Keycloak token verification, RS256 via JWKS (get_current_user)
│   ├── dependencies.py      # get_account (+ first call), require_status, require_admin
│   ├── routers/             # HTTP endpoints — no business logic
│   │   ├── health.py        # GET /health
│   │   ├── auth.py          # /v1/me (read, update, onboarding, delete)
│   │   ├── consents.py      # /v1/me/consents (agreements, history)
│   │   ├── admin.py         # /v1/admin (accounts, status changes, deletion, journal)
│   │   └── erasure.py       # Account deletion shared by both, errors → HTTP
│   ├── schemas/             # Pydantic models — request/response contracts
│   └── services/            # Application logic — only layer that imports cardiolab
│       ├── db.py            # PostgreSQL access, get_repository(), get_connection()
│       ├── accounts.py      # accounts table, status transitions (AccountRepository)
│       ├── audit.py         # audit_log table (administration journal)
│       ├── consents.py      # consents table: rules of a change, current state
│       ├── settings.py      # app_settings table (versions of the consent documents…)
│       ├── first_login.py   # Account created at the first call (checked with Keycloak)
│       ├── keycloak_admin.py # Keycloak admin API client (service account)
│       ├── account_deletion.py  # Erasure: cardiolab data, account, Keycloak user
│       └── migrations.py    # Migration discovery and runner
├── tests/                   # Unit tests + integration tests (marker "integration")
├── Dockerfile               # Production image (multi-stage, non-root)
├── .dockerignore
├── .gitlab-ci.yml           # Centralised pipeline (component python-fastapi)
├── CHANGELOG.md
└── pyproject.toml           # Metadata, dependencies, ruff/pytest/coverage config
```

Planned modules are listed in the [Roadmap](#roadmap).


## API overview

| Method | Endpoint                     | Account status | Description |
|--------|------------------------------|----------------|-------------|
| GET    | `/health`                    | — (public)     | Service health check and version |
| GET    | `/v1/me`                     | any            | User (`id` = Keycloak user id, `email`), account (`status`, `role`, `display_name`, `onboarding_completed`) and HRV profile. Rejected and suspended accounts get their status only (`profile: null`) |
| PATCH  | `/v1/me`                     | approved       | Change the display name (`{"display_name": "..."}`, 1–50 characters). Email and password are changed through Keycloak |
| POST   | `/v1/me/onboarding/complete` | approved       | Record that the welcome screens were seen (all devices) → `204` |
| DELETE | `/v1/me`                     | any (a valid token is enough) | Delete the account, all its data and the login (see [Account deletion](#account-deletion)) → `204` |
| GET    | `/v1/me/consents`            | any            | Current state of every agreement and full history (see [Consents](#consents)) |
| POST   | `/v1/me/consents`            | pending, approved | Agree to or withdraw one document: `{"type": "newsletter", "granted": true, "version": "2026-12"}` → new state |

Business routes are versioned under `/v1`; `/health` stays at the root (Docker healthcheck, monitoring).

Protected routes expect `Authorization: Bearer <access token>`, the token being an access token issued by the Keycloak realm for the audience `cardioanalysis-api`. The user is always identified by the token, never by an id in the path or query (only `/v1/admin/...` routes take an account id). The account status is read from the database on every request, so a suspension applies immediately.

| Situation | Code | `detail.code` |
|---|---|---|
| Missing, invalid or expired token | 401 | — |
| No account, and the Keycloak user is deleted or disabled | 403 | `account_missing` |
| First call with an unverified email | 403 | `email_not_verified` |
| Account status not allowed on this route | 403 | `account_pending`, `account_rejected`, `account_suspended` |
| Not an administrator (`/v1/admin`) | 403 | `admin_only` |
| Account not found (`/v1/admin`) | 404 | `account_not_found` |
| Status change not allowed, or on one's own account (`/v1/admin`) | 409 | `invalid_transition` (+ `current_status`), `own_account` |
| Deleting the only approved administrator | 409 | `last_admin` |
| Withdrawing a required agreement (`age_18`, `terms`, `health_data`) | 409 | `use_account_deletion` |
| Consent for a document version that is not in force | 422 | `consent_version_mismatch` |
| Invalid body or parameter | 422 | — |
| Data deleted but not the Keycloak user: call again | 502 | `auth_deletion_failed` |
| Keycloak's admin API unreachable or not configured (`KEYCLOAK_ADMIN_CLIENT_SECRET`) | 503 | `auth_admin_unavailable` |
| Versions of the consent documents not configured (`app_settings`) | 503 | `consent_versions_unavailable` |
| Database unreachable | 503 | — |

403, 404, 409, 502, `consent_version_mismatch` and 503 responses with a code are `{"detail": {"code": "...", "message": "..."}}`: the front branches on `detail.code`.

### Administration

Reserved to **approved** accounts whose `accounts.role` is `admin` (never read from the JWT). No route returns health data: no measurement, score or HRV profile.

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET    | `/v1/admin/accounts?status=&q=&limit=&offset=` | Accounts, oldest first. `q` searches the display name and the start of the user id (emails are not searchable: they stay in Keycloak). `limit` 1–200 (default 50) |
| GET    | `/v1/admin/accounts/{user_id}` | One account, with who changed its status last |
| POST   | `/v1/admin/accounts/{user_id}/approve` · `/reject` · `/suspend` · `/reactivate` | Status change, recorded in the journal in the same transaction. `/reject` and `/suspend` also end the user's Keycloak sessions (`sessions_revoked`) |
| POST   | `/v1/admin/accounts/bulk` | `{"ids": [...], "action": "approve"}` (1–100 ids): each account processed independently, one result per id (`ok`, `status`, `code`) |
| DELETE | `/v1/admin/accounts/{user_id}` | Delete an account, its data and its login → `204`; `404` only if nothing at all exists for this id; own account → `409 own_account` (use `DELETE /v1/me`) |
| GET    | `/v1/admin/audit?action=&limit=&offset=` | Administration journal, newest first |

Allowed transitions (anything else → `409 invalid_transition`; an administrator cannot change their own status → `409 own_account`):

```
pending ──approve──► approved ──suspend──► suspended
   │                     ▲                      │
   └──reject──► rejected  └──────reactivate─────┘
```

**Ending sessions**: on `reject` and `suspend` (single or bulk), the API also logs the user out of Keycloak, so their refresh tokens stop working and they cannot get new access tokens. The response carries `sessions_revoked`: `true` if Keycloak confirmed, `false` if the call failed. The status change is kept either way: the account is blocked by the API from the next request (the status is read on every call), only the already-issued access token (5 minutes at most) and refresh token stay cryptographically valid. An administrator who sees `false` can suspend again later. `sessions_revoked` is `null` for the other actions.

### Account deletion

Right to erasure (GDPR art. 17): `DELETE /v1/me` (the user) and `DELETE /v1/admin/accounts/{user_id}` (an administrator) delete, in this order:

1. all the user's cardiolab data (measurements, sessions, HRV profile), in one transaction (`HRVRepository.delete_user_data`, cardiolab ≥ 0.6.0);
2. the `accounts` row and, with it, the user's consents (`ON DELETE CASCADE`), with an `account.delete` journal entry in the same transaction (`by`: `self` or `admin`, whether an account existed, number of health rows deleted; no name, no email);
3. the Keycloak user, through the admin API (service account `KEYCLOAK_ADMIN_CLIENT_*`): their login and sessions disappear.

Each step does nothing when its data is already gone, so the call is safe to repeat. If step 3 fails, the route answers `502 auth_deletion_failed`: the data is already deleted and calling again finishes the job (the user's token is still valid, `DELETE /v1/me` only needs a valid token, not an account). The only approved administrator cannot be deleted (`409 last_admin`). A token issued before the deletion stays cryptographically valid until it expires (5 minutes at most), but every other route answers `403 account_missing`: Keycloak no longer knows the user, so the first-call check refuses to recreate the account.

### Consents

Agreements are dated and versioned (GDPR art. 7.1: proof of consent), in the `consents` table (migration `A004`). Five documents: `age_18`, `terms`, `health_data` (**required**) and `contact`, `newsletter` (optional).

* **Append only**: each change adds a row (`version`, `granted`, `recorded_at` = server time, `source`: `signup`, `profile` or `reconsent`); rows are never updated (a database trigger refuses it). The current state of a document is its latest row; `GET` lists every document, `granted: null` when never answered.
* **Version in force**: the `consent_versions` setting (table `app_settings`, migration `A003`) gives the version of each document. Only that version can be agreed to (otherwise `422 consent_version_mismatch`), so a page showing an old text cannot record an agreement to it. When a document gets a new version, earlier answers show `up_to_date: false`; agreeing again is recorded as a `reconsent`.
* **Withdrawal**: `contact` and `newsletter` can be withdrawn at any time, without effect on the account. Withdrawing a required agreement is answered by `409 use_account_deletion`: the service cannot be used without it, so the front offers the account deletion, which also erases the consents.
* Repeating the current state (same answer, same version) writes nothing.
* Rejected and suspended accounts can read their agreements, not change them.

Until the admin settings route exists, a document version is changed in SQL, for instance `UPDATE cardioanalysis.app_settings SET value = jsonb_set(value, '{terms}', '"2027-03"'), updated_at = now() WHERE key = 'consent_versions';`.

Planned endpoints are listed in the [Roadmap](#roadmap).

## Development

```bash
# Lint
uv run ruff check .
uv run ruff format --check .

# Tests (coverage measured on app/, minimum 80 %)
uv run pytest --cov --cov-report=term-missing

# Dependencies
uv add <package>             # runtime dependency
uv add --dev <package>       # dev tool
uv lock --upgrade-package <package> && uv sync   # upgrade one dependency
```

The CI installs with `uv sync --frozen`: it fails if `uv.lock` is out of date with `pyproject.toml` (run `uv lock` and commit both files).

Integration tests (marker `integration`) run when `DB_HOST_TEST` is set. Locally, `tests/conftest.py` starts the Postgres of the local stack (`IDENTITY_DIR`) if needed, and stops it at the end if it started it. In GitLab CI, a disposable `postgres` service is used instead (`PYTEST_DATABASE: "postgres"` in `.gitlab-ci.yml`).

Unit tests never need Keycloak: tokens are signed with a throwaway RSA key and checked against a fake JWKS (`tests/tokens.py`). End-to-end tests against the real Keycloak (marker `keycloak`: real access, ID and refresh tokens of a throwaway user) are deselected by default and run with:

```bash
uv run pytest -m keycloak   # starts Postgres + Keycloak if needed, stops what it started
```


## Roadmap

| Version | Content |
|---------|---------|
| v0.1.0  | ✅ Project scaffold, `/health`, GitLab CI |
| v0.2.0  | ✅ Authentication with a self-hosted Supabase (JWT verification, `/me`), Docker image, Python 3.13 and uv |
| v0.3.0  | **Accounts and beta**: `/v1` prefix and API database migrations, accounts and statuses, administration and audit, account deletion (`DELETE /me`), consents, beta survey, registration hook and waiting list, feature flags, e-mails |
| v0.4.0  | **Profile and import**: `PUT /me/profile`, file import in two steps (preview, then commit) using the cardiolab parsers (Polar, HRV4Training, Garmin, Apple Health) and analyses (resting, orthostatic), `/measurements`, raw file storage |
| v0.5.0  | **Fitness**: readiness (today and history), baseline (`/me/baseline`), monitoring, CSV export |
| v0.6.0  | **Training**: workouts, training load (ATL/CTL/TSB), calendar, sports reference |
| v0.7.0  | **GDPR and beta**: personal data export, purge after 30 days, consent renewal, beta statistics — **beta opening** |
| v0.8.0  | **Tests**: summaries, history and comparison for the cardiolab protocols (coherence, HRR, drift, VO2max...) |
| later   | Alerts, training zones, dashboard, sensors |

See [CHANGELOG.md](CHANGELOG.md) for what each release contains.

## License

AGPLv3 — see [LICENCE](LICENCE).
