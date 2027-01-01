# cardioanalysis-api

[![Pipeline](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/badges/main/pipeline.svg)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/-/pipelines?ref=main)
[![Coverage](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/badges/main/coverage.svg)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/-/pipelines?ref=main)
[![Latest release](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/-/badges/release.svg)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/-/releases)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api/-/blob/main/LICENCE)

REST API of the **cardioanalysis** platform, which tracks heart rate variability (HRV) for fitness and training.

The API does two jobs:
- it exposes the [cardiolab](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/core/cardiolab) analysis library over HTTP;
- it handles what a multi-user service needs around that library: accounts and beta access, administration, GDPR consents and rights, and features that can be switched on and off without a deployment.

It is built with **FastAPI** and **Python 3.13**, on **PostgreSQL** and **Keycloak**. The API is a thin layer that validates and routes requests; all scientific computation stays in cardiolab.

## Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Authentication and authorization](#authentication-and-authorization)
4. [Getting started (local)](#getting-started-local)
5. [Configuration](#configuration)
6. [API reference](#api-reference)
7. [Database and migrations](#database-and-migrations)
8. [Tests](#tests)
9. [Development](#development)
10. [CI/CD and Docker image](#cicd-and-docker-image)
11. [Roadmap](#roadmap)
12. [License](#license)


## Overview

| Component | Role |
|---|---|
| **cardioanalysis-api** (this repository) | HTTP API: accounts, rights, consents and features today; HRV endpoints from v0.4.0 |
| [**cardiolab**](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/core/cardiolab) | Python library: sensor parsers (Polar, Garmin, HRV4Training, Apple Health), HRV protocols, scores and database access |
| **Keycloak** | Identity provider: accounts, login, password policy, e-mail verification and sessions. It issues the access tokens |
| **PostgreSQL** | A single database with a `cardioanalysis` schema. It holds both the API's tables and cardiolab's tables, linked by the Keycloak user id |
| Web front (planned) | Logs in through Keycloak and calls this API |

Available today (v0.3.0):
- **Accounts**: an account is created at the user's first call, then an administrator approves it (beta).
- **Administration**, with an audit journal.
- **Account deletion** (right to erasure).
- **Consents**, dated and versioned.
- **Beta survey**: optional and kept apart from the account.
- **Registration periods**: closing date, cap on accounts, manual or automatic approval.
- **Waiting list** while registration is closed or full.
- **E-mails**: account opened, request not accepted, registration open again; new request for the administrator.
- **Feature flags**.

[Importing a measurement](#file-import), at rest or orthostatic, is available. The other HRV endpoints (measurements, readiness, training load and tests) come in later versions; see the [Roadmap](#roadmap).

The functional specifications (numbered rules), the manual test procedures and the development guide are in [docs/](docs/README.md), in French.

## Architecture

### Layers

```
Client ── Authorization: Bearer <access token>
  │
  ▼
app/main.py            FastAPI application, routers under /v1 (/health at the root)
  │
  ├─ app/auth/           verify the Keycloak access token (RS256, cached public keys)  → 401 / 503
  ├─ app/dependencies.py token → account → status / admin role / feature               → 403
  ├─ app/routers/        HTTP only: validate input (schemas), call a service, map errors to HTTP
  ├─ app/schemas/        Pydantic request and response models
  └─ app/services/       business rules (pure functions), SQL repositories, cardiolab, Keycloak admin API
        │
        ├── PostgreSQL
        ├── cardiolab
        └── Keycloak admin API (service account)
```

Rules between layers:
- A router never runs SQL and never imports cardiolab.
- A service never handles HTTP.
- Only `app/config.py` reads the environment.

Each business rule is a pure function, so it can be tested without a database. Examples: account status transitions, consent changes and feature access. Each table has a repository class, which unit tests replace with an in-memory fake.

### Project structure

```
cardioanalysis-api/
├── app/
│   ├── main.py               # FastAPI app, router registration (/v1 prefix)
│   ├── config.py             # Settings from environment variables / .env (ENV_FILE)
│   ├── cors.py               # Web sites allowed to call the API from a browser
│   ├── uploads.py            # Size limit of the uploaded files
│   ├── auth/                 # Access token verification → CurrentUser (get_current_user)
│   ├── dependencies.py       # get_account (+ first call), require_status, require_admin, require_feature
│   ├── routers/              # HTTP endpoints, no business logic
│   │   ├── health.py         #   GET /health
│   │   ├── auth.py           #   /v1/me (read, update, onboarding, delete)
│   │   ├── profile.py        #   PUT /v1/me/profile
│   │   ├── imports.py        #   /v1/imports (preview, then import)
│   │   ├── workouts.py       #   /v1/workouts
│   │   ├── workout_views.py  #   Answers shared by workouts and imports
│   │   ├── training_load.py  #   /v1/training-load
│   │   ├── calendar.py       #   /v1/calendar
│   │   ├── periods.py        #   Days and periods asked for, shared
│   │   ├── reference.py      #   /v1/reference (sports)
│   │   ├── consents.py       #   /v1/me/consents
│   │   ├── beta_survey.py    #   /v1/me/beta-survey
│   │   ├── features.py       #   /v1/me/features, /v1/admin/features
│   │   ├── registration.py   #   /v1/public/registration, /v1/admin/settings/registration
│   │   ├── waitlist.py       #   /v1/public/waitlist, /v1/admin/waitlist
│   │   ├── admin.py          #   /v1/admin (accounts, status changes, deletion, journal)
│   │   └── erasure.py        #   Account deletion shared by /me and /admin
│   ├── schemas/              # Pydantic models: request/response contracts
│   ├── services/             # Application logic, the only layer that imports cardiolab
│   │   ├── db.py             #   PostgreSQL connection, cardiolab repository
│   │   ├── accounts.py       #   accounts table, status transitions
│   │   ├── first_login.py    #   Account created at the first call (checked with Keycloak)
│   │   ├── keycloak_admin.py #   Keycloak admin API client (service account)
│   │   ├── mailer.py         #   SMTP sending (ssl / starttls / none)
│   │   ├── mail_templates.py #   Content of the e-mails (French)
│   │   ├── notifications.py  #   Which e-mail after which action
│   │   ├── account_deletion.py # Erasure: cardiolab data, account, Keycloak user
│   │   ├── audit.py          #   Administration journal
│   │   ├── profile.py        #   Sports profile: estimated HRmax, locked choices
│   │   ├── imports.py        #   Recording files: reading, refusals, preview
│   │   ├── measurements.py   #   Measurements: analysis, storage, scores of the next days
│   │   ├── workouts.py       #   Workouts: storage, load, missing data
│   │   ├── training_load.py  #   Fatigue, fitness, freshness, totals
│   │   ├── calendar.py       #   Measured mornings and workouts, regularity
│   │   ├── sports.py         #   Sports reference, from cardiolab
│   │   ├── consents.py       #   Consent rules and history
│   │   ├── settings.py       #   app_settings table
│   │   ├── beta_survey.py    #   Beta survey: versioned questions, answers
│   │   ├── features.py       #   Feature access rule, states and overrides
│   │   ├── registration.py   #   Registration periods: open, closing date, cap
│   │   ├── rate_limit.py     #   Per-address limit of the public routes
│   │   ├── waitlist.py       #   Waiting list: retention, claims, sending
│   │   └── migrations.py     #   Migration discovery and runner
│   ├── migrations/           # SQL migrations of the API's tables (A<nnn>__*.sql)
│   ├── migrate.py            # Command line: python -m app.migrate
│   └── accounts.py           # Command line: python -m app.accounts (first administrator)
├── tests/                    # Unit, integration and end-to-end tests (see Tests)
├── build/Dockerfile          # Production image (multi-stage, non-root, no pip)
├── .gitlab-ci.yml            # Centralised pipeline (component python-fastapi)
├── pyproject.toml, uv.lock   # Dependencies; ruff, pytest and coverage settings
├── .env.example              # Configuration template (fictitious values)
└── CHANGELOG.md
```


## Authentication and authorization

### Tokens

A **Keycloak realm** handles accounts, login, password policy, brute-force protection and e-mail verification. The API never sees a password.

1. The user logs in with Keycloak. The web front uses the authorization code flow with PKCE.
2. Keycloak issues a short-lived **access token** (a JWT signed with RS256, valid 5 minutes) and a single-use refresh token.
3. The client calls the API with `Authorization: Bearer <access token>`.
4. The API verifies the token **locally**. It fetches the realm's public keys once from the JWKS endpoint and caches them, so it does not call Keycloak on each request. It refetches them once when Keycloak rotates its keys. It checks:
   - the algorithm: RS256 only, which rules out `HS256` and `none` confusion attacks;
   - the signature;
   - the issuer (`iss`);
   - the audience (`aud` = `cardioanalysis-api`);
   - the token type: an access token, not an ID or refresh token;
   - the expiry.

   An invalid token gets `401`. If the keys cannot be fetched, the API answers `503 auth_unavailable`.
5. The API identifies the user by the token's `sub` claim (the Keycloak user id), **never** by an id in the path or query. Only `/v1/admin/...` routes take an account id.

### From token to rights

Each protected route runs these checks in order:

| Step | Where | Refusal |
|---|---|---|
| **Account**: the `accounts` row for `sub` (see [First call](#first-call)) | `get_account` | `403 account_missing`, `403 email_not_verified` |
| **Status**: `pending` → `approved` / `rejected`, and `approved` ⇄ `suspended`. It is read from the database on every request, so a suspension applies at once | `require_status` | `403 account_<status>` |
| **Role**: `user` or `admin`. It is read from `accounts.role`, never from the token | `require_admin` | `403 admin_only` |
| **Feature**: the feature's state and any per-account override | `require_feature(key)` | `403 feature_disabled` |

The API also calls Keycloak's **admin API** through a service account that only has the `manage-users` role. It uses this to:
- check a user at their first call;
- delete a user when their account is deleted;
- end a user's sessions when the account is suspended or rejected.

### First call

The account is created the first time a user calls a protected route, **if registration is open** (see [Registration periods](#registration-periods)); otherwise `403 registration_closed` or `403 registration_full`, and nothing is created. The API then asks Keycloak once whether the user still exists, is enabled and has verified their e-mail:

- **Yes**: the API creates a user account, `pending` (or `approved` with automatic approval), named after the Keycloak first name (`Utilisateur` if that name is empty), and records it in the journal (`account.create`, source `first_login`). If two first calls arrive at the same time, only one account is created.
- **User deleted or disabled**: `403 account_missing`, and nothing is created. This means a token issued before a deletion cannot bring the account back.
- **E-mail not verified**: `403 email_not_verified`.
- **Keycloak's admin API unreachable**: `503 auth_admin_unavailable`.

The e-mail is never copied into the database. After the first call, Keycloak is not called again.


## Getting started (local)

### Requirements

- [uv](https://docs.astral.sh/uv/) `0.13.6`. It installs Python 3.13 if needed.
- Docker, to run PostgreSQL and Keycloak locally.
- A **PostgreSQL 17** database, with a `cardioanalysis` schema owned by the application role.
- A **Keycloak 26** realm `cardioanalysis` with these clients:
  - `cardioanalysis-api`: bearer-only, gives the token audience;
  - `cardioanalysis-admin`: service account with the `manage-users` role and the `kc-admin-api` scope;
  - for manual tests, a public client that allows direct grants.

Bring your own Docker Compose stack: the maintainer's one is private. Set the folder of its compose file with `IDENTITY_DIR` (see [Configuration](#configuration)) and the tests start and stop it. What it must contain is listed in [docs/tests-manuels/00_preparation.md](docs/tests-manuels/00_preparation.md) (in French).

### Install and run

```bash
uv sync                                   # .venv with runtime + dev dependencies, as pinned in uv.lock
cp .env.example .env                      # then fill in the database and Keycloak settings
uv run python -m app.migrate --status     # list the pending API migrations
uv run python -m app.migrate              # apply them
uv run uvicorn app.main:app --reload --port 8001
```

- Interactive documentation: `http://localhost:8001/docs`, with `API_DOCS_ENABLED=true` in `.env`. Use *Authorize* with a Keycloak access token.
- Health check: `curl http://localhost:8001/health`.
- To use another environment file: `ENV_FILE=.env.other uv run uvicorn app.main:app --port 8001`.

### First administrator

No API route can grant the admin role. The first administrator of an environment is created from the command line, by someone who already has access to the database (same `DB_*` settings as the API). `<user_id>` is the Keycloak user id, i.e. the token's `sub`:

```bash
uv run python -m app.accounts create <user_id> --display-name <name> --status approved --role admin
uv run python -m app.accounts set-role <user_id> admin|user
uv run python -m app.accounts list [--status pending]
```

`create` and `set-role` are recorded in the administration journal with source `cli`.


## Configuration

Settings are environment variables. They are read from `.env` at the project root, or from the file named by `ENV_FILE`. A `.env` file is never committed; `.env.example` holds fictitious values.

| Variable | Description | Default / example |
|----------|-------------|---------|
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | Application database, accessed with the role that owns the application schema | `localhost`, `5432`… |
| `DB_SCHEMA` | Application schema: the API tables and the migration tracking table | `cardioanalysis` |
| `KEYCLOAK_ISSUER` | Realm URL, exactly as in the tokens' `iss` claim. Public keys are read from `{issuer}/protocol/openid-connect/certs`. If empty, protected routes answer `503`. Must use `https`, except on `localhost`, `127.0.0.1` or `::1`: otherwise the API refuses to start | `https://auth.example.com/realms/cardioanalysis` |
| `KEYCLOAK_ALLOW_INSECURE_HTTP` | `true`: accept a plain-`http` issuer on another machine, with a warning in the log at every start. Only for a private network without HTTPS yet; never in a test or production environment | `false` |
| `KEYCLOAK_AUDIENCE` | Audience the access tokens must carry | `cardioanalysis-api` |
| `KEYCLOAK_ADMIN_CLIENT_ID`, `KEYCLOAK_ADMIN_CLIENT_SECRET` | The API's service account (`client_credentials`, `manage-users` role only). The secret is never logged or returned. If it is empty, first calls, deletions and suspensions answer `503 auth_admin_unavailable` | `cardioanalysis-admin`, — |
| `DB_HOST_TEST`, `DB_PORT_TEST`, `DB_NAME_TEST`, `DB_USER_TEST`, `DB_PASSWORD_TEST`, `DB_SCHEMA_TEST` | Database for the integration tests. Never point it at a real database | — |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` | SMTP server of the API's e-mails (see [E-mails](#e-mails)). `SMTP_SECURITY`: `ssl` (port 465), `starttls` (587) or `none` (local Mailpit only, no password). Empty host → no e-mail is sent | `smtp.example.com`, `465`, `ssl` |
| `SMTP_USER`, `SMTP_PASSWORD` | SMTP account. The password is never logged; it is refused over `none` | —, — |
| `SMTP_SENDER`, `SMTP_SENDER_NAME` | Sender address and display name | `no-reply@example.com`, `cardioanalysis` |
| `MAIL_REPLY_TO` | Where replies go (a mailbox someone reads) | `contact@example.com` |
| `MAIL_ADMIN_TO` | Recipient of the « new request » notification; empty → none | `admin@example.com` |
| `APP_URL` | Public address of the site, for the links in the e-mails; empty → no link | `https://app.example.com` |
| `CORS_ALLOWED_ORIGINS` | Web sites allowed to call the API from a browser: comma-separated origins, without a trailing slash (`http://localhost:5173` for a local Vite site). Empty → none. `*` or a malformed origin stops the start. Cookies are never accepted | `https://app.example.com` |
| `ALLOWED_HOSTS` | Host names accepted in the `Host` header, comma-separated; `*.example.com` accepts its sub-domains. Another name → `400 invalid_host`. `/health` is exempt (Docker and Kubernetes probes call it by address). Empty → no check: set it at every deployment | `api.example.com` |
| `API_DOCS_ENABLED` | `true`: publish `/docs`, `/redoc` and `/openapi.json`. Default `false`: the three answer `404` | `true` (local machine) |
| `IMPORT_MAX_SIZE_MB` | Maximum size of an uploaded file, in MB; over it → `413 file_too_large` | `10` |
| `PUBLIC_RATE_LIMIT_PER_MINUTE` | Calls per minute and per client address on `/v1/public/*`; over it → `429 rate_limited`. Behind a reverse proxy, see `FORWARDED_ALLOW_IPS` | `30` |
| `FORWARDED_ALLOW_IPS` | Read by uvicorn, which the image starts with `--proxy-headers`: addresses of the reverse proxies whose `X-Forwarded-For` is trusted, comma-separated. Give the proxy's address only, never `*` (see [Behind a reverse proxy](#behind-a-reverse-proxy)) | `127.0.0.1,::1` |
| `WAITLIST_RETENTION_DAYS` | Days after which a waiting-list address never notified is deleted | `365` |
| `WAITLIST_MAX_ENTRIES` | Maximum size of the waiting list; past it, new addresses are not added (same answer) | `10000` |
| `ENV_FILE` | Env file to load instead of `.env` | `.env` |
| `IDENTITY_DIR`, `IDENTITY_ENV_FILE` | Local Docker Compose stack (Postgres + Keycloak) that the tests start. The folder is relative to the project root, or absolute; the env file is relative to that folder. Empty folder → nothing is started | `../my-local-stack`, `.env` |

The application version shown by `/health` and OpenAPI is taken from `version` in `pyproject.toml`.

### Server logs

uvicorn writes one line per request, with its time, method, route and status:

```
2026-12-21 08:14:03,512 INFO:     "POST /v1/imports HTTP/1.1" 201 Created
2026-12-21 08:15:40,027 INFO:     "DELETE /v1/measurements/{protocol}/{day} HTTP/1.1" 204 No Content
```

- **No client address.** It is replaced by `-` for every request.
- **No value from the URL.** The path is replaced by its route template: no user id, no measurement date. A query string becomes `?…`, and a path that matches no route becomes `(unknown route)`.
- **No health data.** Form fields and file contents are never logged, and cardiolab's warnings, which quote values of the recording, are silenced.
- **Reverse proxy.** A proxy in front of the API keeps its own access logs: configure it with the same rule (no address, no path values).


## API reference

Business routes are under `/v1`. `/health` stays at the root. The full, always up-to-date contract is the OpenAPI documentation at `/docs` (when `API_DOCS_ENABLED=true`).

### Current user

| Method | Endpoint | Account status | Description |
|--------|----------|----------------|-------------|
| GET    | `/health` | — (public) | Health check and version |
| GET    | `/v1/me` | any | The user (`id`, `email`), their account (`status`, `role`, `display_name`, `onboarding_completed`) and [sports profile](#sports-profile). Rejected and suspended accounts get only their status (`profile: null`) |
| PATCH  | `/v1/me` | approved | Change the display name: `{"display_name": "..."}`, 1–50 printable characters (no control, invisible or direction character: `422`). E-mail and password are changed in Keycloak |
| PUT    | `/v1/me/profile` | approved, required agreements given | Create or replace the [sports profile](#sports-profile) (`?recalculate=true` to confirm new training loads) → the profile, as in `GET /v1/me` |
| POST   | `/v1/me/onboarding/complete` | approved | Record that the user has seen the welcome screens (applies to all devices) → `204` |
| DELETE | `/v1/me` | any (a valid token is enough) | Delete the account, all its data and the login → `204` (see [Account deletion](#account-deletion)) |
| GET    | `/v1/me/consents` | any | Current state of every agreement, with the full history (see [Consents](#consents)) |
| POST   | `/v1/me/consents` | pending, approved | Agree to or withdraw one document, e.g. `{"type": "newsletter", "granted": true, "version": "2026-12"}` → the new state |
| GET    | `/v1/me/beta-survey` | pending, approved | Survey version to answer and the user's answers, or `null` (see [Beta survey](#beta-survey)) |
| PUT    | `/v1/me/beta-survey` | pending, approved | Create or replace the answers: `{"version": "2026-12", "answers": {"source": "linkedin", "sports": ["trail"]}}` |
| DELETE | `/v1/me/beta-survey` | pending, approved | Delete the answers → `204` (safe to repeat) |
| GET    | `/v1/me/features` | approved | Features the user can use, e.g. `{"features": [{"key": "readiness", "beta": false}, …]}`. The front builds its menu from this list (see [Features](#features)) |

### Sports profile

`PUT /v1/me/profile` replaces the whole profile. Every field is required, so that a forgotten one never erases a stored value; physical data may be `null`.

| Field | Values |
|---|---|
| `primary_protocol` | Main daily measurement: `resting`, `orthostatic` |
| `load_method` | Training load method: `hrv`, `banister`, `rpe` |
| `sex` | `male`, `female` or `null` |
| `birth_year` | Age reached this year between 18 and 100, or `null` |
| `height_cm`, `weight_kg` | 100–250, 25–300, or `null` |
| `hr_max`, `hr_rest` | Whole numbers, 100–230 and 25–120, or `null`; `hr_rest` lower than `hr_max` |

- **Agreements.** Without one of the three required agreements (`age_18`, `terms`, `health_data`) the answer is `403 consent_required`, with the first missing one in `consent_type`. The front asks for it, records it with `POST /v1/me/consents`, then sends the request again.
- **Maximum heart rate.** The response adds `hr_max_used`: `hr_max`, or an estimate from the birth year (Tanaka, computed by cardiolab) when it is `null`. The estimate is never stored. `hr_max_source` tells where `hr_max_used` comes from: `provided`, `tanaka`, `field_test`, `observed`, or `null` if unknown. Sending back an unchanged `hr_max` keeps its source.
- **Training loads.** `load_method`, `primary_protocol`, `hr_max`, `hr_rest` and `sex` are used to compute the loads of the workouts: when one changes, all the loads are computed again with the profile, in one transaction. If an existing load would change or be cleared, the answer is first `409 recalculation_required`, with `"workouts": {"total": 120, "changed": 95, "cleared": 25}` (`cleared`: the new method lacks a value, the workout becomes pending), and nothing is written. Send the request again with `?recalculate=true` once the user has confirmed. Loads that were only pending are completed without asking. Readiness scores never change.

### File import

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| POST   | `/v1/imports/preview` | approved, feature of the format | Say what a recording file holds (form field `file`). Nothing is recorded |
| POST   | `/v1/imports` | approved, feature of the format, required agreements given | Analyse and record a measurement (form fields `file`, `protocol`, `date`, `replace`) → `201`, or `200` if it replaced one |
| POST   | `/v1/imports/workout` | approved, `import.garmin_fit` and `training.sessions`, required agreements given | Record the workout of a FIT file (form fields `file`, `date`, and optionally `sport`, `duration_min`, `hr_mean`, `rpe`, `notes`, `allow_duplicate`) → `201`, as [`/v1/workouts`](#workouts) |

**Preview**

```json
{
  "format": "rr_text",
  "suggested_type": "resting",
  "reason": "5.0 min at a stable heart rate (67 bpm), without a change of position",
  "date": null,
  "n_beats": 330,
  "duration_sec": 297.2,
  "quality": {"grade": "good", "artifact_pct": 0.0},
  "workout": null
}
```

- **Files.** Text with one RR interval (ms) per line, CSV with an RR column (Polar, Elite HRV, Garmin export), or a FIT activity (`garmin_fit`: Garmin, training apps). The format is recognised from the content, not from the extension.
- **Features.** `import.polar` opens text and CSV files, `import.garmin_fit` FIT files. The format is told from the first bytes, before the file is read: a closed one answers `403 feature_disabled`.
- **Type.** `resting`, `orthostatic`, `workout` or `unknown`: a suggestion for the user to confirm. `reason` is cardiolab's sentence, in English.
- **Date.** `null` when the file does not say it, never today's date: the front asks the user.
- **Quality.** Computed once the artefacts are corrected. `artifact_pct` is the share of corrected beats.
- **Nothing is kept.** The file is erased as soon as it is read, even after an error; its name is neither logged nor returned. The front sends it again to import it.
- **Limits.** `IMPORT_MAX_SIZE_MB`, and 10,000 lines or beats in any format (about 2.5 h at rest, `422 recording_too_long`) because the analysis time grows with the number of beats. The front should check the size first: when the API refuses a large file before its end, a browser may report a network error instead of the `413`.

**FIT files** (Garmin)

- **RR intervals.** A watch writes them only with HRV logging on and a chest strap. Without them, an activity that is not a workout answers `422 no_rr_intervals`: the front explains the setting.
- **Workouts.** An activity with a sport, known to cardiolab or not, is a workout: `suggested_type` is `workout`, `n_beats` 0 and `quality` `null` (its beats are not used, so their number is not limited), and `workout` gives what to check: `{"start_time": "2026-01-15T06:30:00Z", "sport": "running", "duration_min": 61.5, "hr_mean": 142.0}`. `duration_min` and `hr_mean` are `null` when absent or impossible. Sent as a measurement, it answers `422 workout_not_supported`. An activity without a precise sport (`training`, breathing, other) is judged on its beats.
- **Importing a workout.** `date` is the user's own day, sent by the site. `sport`, `duration_min` and `hr_mean` replace the values of the file. The duration is the time of the watch's timer, without the pauses; without a usable timer, it runs from the first to the last record. The same file is accepted once (`409 workout_already_imported`, final); a workout entered by hand with the same date and sport answers `409 workout_exists`, to be confirmed with `allow_duplicate=true`.
- **Date.** The start of the activity, in UTC: the user confirms it.
- **Limits.** 1 MB (`413 file_too_large`, `max_size_mb` 1): the reader (`fitdecode`, through `cardiolab[garmin]`) takes 4 to 6 s per MB, and a 30-minute measurement is under 100 KB. For a measurement, the 10,000 beats are counted once the file is read, before the quality. One FIT file is read at a time: a request waits 10 s at most, then answers `503 import_busy` with `Retry-After` (the front tries again). A damaged file answers `422 unreadable_file`, never `500`.

**Import**

```json
{
  "protocol": "resting",
  "date": "2026-12-19",
  "score": 62.4,
  "rmssd": 41.5,
  "mean_hr": 66.6,
  "duration_sec": 297.2,
  "quality": {"grade": "good", "artifact_pct": 0.0}
}
```

- **Fields.** `protocol` is `resting` or `orthostatic`; `date` is `YYYY-MM-DD`, not in the future; `replace` is `false` by default. The `Location` header gives the address of the measurement.
- **One measurement per day and protocol.** A resting measurement and an orthostatic test can share a day. If the day already has one of this protocol, the answer is `409 measurement_exists`, with its summary in `detail.measurement`, and nothing is written. The front warns the user, then sends the request again with `replace=true`.
- **Score.** Readiness, 0 to 100, compared with the previous days of the same protocol (50 until there are 6 previous days). Adding or replacing a measurement recomputes the scores of the following days, and the training loads built from them, in the same transaction.
- **What is stored.** The results and the RR intervals. The file and its name are not.
- **Length.** At rest, 1 minute at least. 2,000 beats at most (about 30 minutes). One analysis runs at a time.

**Orthostatic test**: about 5 minutes lying, then 5 minutes standing, in one recording.

```json
{
  "protocol": "orthostatic",
  "date": "2026-12-20",
  "score": 62.4,
  "standing_score": 74.5,
  "hr_rise": {"bpm": 24.3, "level": "usual", "low_below": 5, "high_above": 30},
  "supine": {"duration_sec": 315.0, "mean_hr": 56.2, "rmssd": 78.1, "quality": {"grade": "good", "artifact_pct": 0.0}},
  "transition": {"duration_sec": 14.0, "peak_hr": 92.0},
  "standing": {"duration_sec": 280.0, "mean_hr": 80.5, "rmssd": 14.2, "quality": {"grade": "good", "artifact_pct": 0.0}},
  "duration_sec": 609.0,
  "quality": {"grade": "good", "artifact_pct": 0.0}
}
```

- **Change of position.** Found by cardiolab: the heart rate rises by at least 10 bpm and stays higher. Without it, or with a lying or standing phase under 4 minutes: `422 phases_not_detected`.
- **Two scores.** `score` is the readiness, from the lying phase compared with the previous tests. `standing_score` is the response to standing and depends on no other day.
- **Reference.** `hr_rise.level` is `low`, `usual` or `high`, with its limits. It is not a diagnosis: the front explains it, and no medical interpretation is returned.

### Measurements

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| GET    | `/v1/measurements` | approved | The user's measurements, most recent first (query `protocol`, `from`, `to`, `limit`, `offset`) |
| GET    | `/v1/measurements/export.csv` | approved | The measurements of a protocol as a CSV file (query `protocol`, `from`, `to`) |
| GET    | `/v1/measurements/{protocol}/{day}` | approved | One measurement with every computed value |
| GET    | `/v1/measurements/{protocol}/{day}/series` | approved | The points of one chart (query `kind`, `phase`) |
| DELETE | `/v1/measurements/{protocol}/{day}` | approved | Delete a measurement and its RR intervals → `204` |

**List**

```json
{
  "items": [
    {"protocol": "resting", "date": "2026-12-19", "score": 62.4, "rmssd": 41.5, "mean_hr": 66.6, "duration_sec": 297.2, "quality": {"grade": "good", "artifact_pct": 0.0}}
  ],
  "total": 42,
  "limit": 30,
  "offset": 0
}
```

- **Items.** The same summary as the import, for resting measurements and orthostatic tests. On the same day, the resting measurement comes first.
- **Filters.** `protocol` is `resting` or `orthostatic`; `from` and `to` (`YYYY-MM-DD`) are both included. `from` after `to` → `422 invalid_period`.
- **Pages.** `limit` is 30 by default, 100 at most; `total` counts every measurement found by the filters.

**Detail**: the summary, plus `spectral_method` and `metrics`, the 19 values computed by cardiolab: `rmssd`, `ln_rmssd`, `sdnn`, `pnn50`, `mean_hr`, `vlf`, `lf`, `hf`, `lf_hf`, `hf_pct`, `lf_nu`, `hf_nu`, `hf_hr`, `sd1`, `sd2`, `sd_ratio`, `dfa_alpha1`, `apen`, `sampen`. Their units are in the OpenAPI schema (`HrvMetrics`); a value that cannot be computed is `null`. An orthostatic test has `metrics` in `supine` and `standing`, and `changes` between the two:

```json
{
  "changes": {"delta_rmssd": 34.3, "hf_response_pct": -97.3, "hf_hr_pct_change": 97.9, "lf_hr_pct_change": -99.1, "lf_hf_ratio_change": 0.42}
}
```

- **Rights.** An approved account is enough: no agreement and no feature. A user can see and delete their data while the import is closed. Another user's measurement answers `404 measurement_not_found`, as one that does not exist.
- **Deletion.** Definitive, RR intervals included; the front asks for confirmation. The scores of the following days of the same protocol are recomputed, and so are the training loads built from them. The load of the deleted day is cleared (`trimp = null`) until a new measurement of that day is imported. Deleting again answers `404`.
- **Not in the admin journal.** Imports and deletions by a user of their own data are not recorded in the audit journal: together, they would form the user's measurement history.

**CSV export**: `GET /v1/measurements/export.csv?protocol=resting&from=&to=`, one file per protocol (`protocol` is required), one line per measurement, oldest first.

- **Format.** Made for a French spreadsheet: `;` between the cells, decimal comma, UTF-8 with a byte order mark, dates as `YYYY-MM-DD`. In pandas: `read_csv(path, sep=";", decimal=",")`. Values are rounded to 4 decimals; a missing one is an empty cell.
- **Columns.** `date`, `score`, `quality`, `artifact_pct`, `duration_sec`, `spectral_method`, then the 19 values of the detail with their unit (`rmssd_ms`, `mean_hr_bpm`, `hf_ms2`…; `hf_share` is `hf_pct`, from 0 to 1). For the orthostatic test, they are prefixed with `supine_` and `standing_`, after `standing_score`, `hr_rise_bpm`, the transition and the changes between the phases.
- **No formula.** The file holds no free text; a text starting with `=`, `+`, `-`, `@`, a tab or a carriage return would get a leading apostrophe.
- **Name.** `cardioanalysis-resting.csv` or `cardioanalysis-orthostatic.csv`, in `Content-Disposition`, which the site can read (CORS).

**Chart series**: computed on demand from the stored RR intervals, nothing more is stored. The API returns points only; the site draws interactive charts and shows each point's exact values on hover.

| `kind` | Points | Other fields |
|--------|--------|--------------|
| `rr`, `hr` | `t` (s) and `values` (ms or bpm), one per beat, over the whole measurement | `corrected_sec`, `duration_sec`, `phases` (test only) |
| `spectrum` | `freqs` (Hz) and `psd` (ms²/Hz), up to 0.4 Hz | `method`, `bands`, `band_powers` (ms²) |
| `poincare` | `rr_n` and `rr_n1` (ms), each interval against the next | `sd1`, `sd2`, `sd_ratio`, `center` |

```json
{
  "kind": "hr",
  "units": {"t": "s", "values": "bpm", "corrected_sec": "s"},
  "t": [0.912, 1.808, 2.731],
  "values": [65.79, 66.96, 65.01],
  "corrected_sec": [],
  "duration_sec": 609.9,
  "phases": {"supine": {"start_sec": 0.0, "end_sec": 317.0}, "transition": {"start_sec": 317.0, "end_sec": 329.0}, "standing": {"start_sec": 329.0, "end_sec": 609.9}}
}
```

- **The beats of the analysis.** Artefacts corrected and impossible values removed, as cardiolab does: the values of the detail are found again (band powers are the areas of the spectrum; SD1 and SD2 those of the cloud). `corrected_sec` gives the times of the corrected beats, for the site to mark them.
- **Orthostatic test.** `phases` places the lying, transition and standing phases on the time axis. The spectrum and the cloud are those of one phase: `phase=supine` (default) or `standing`.
- **Refusals.** `422 phase_not_available` for a phase on a resting measurement or a series over time; `404 raw_data_missing` for a measurement without stored RR intervals (older imports); `422 phases_not_detected` if the current cardiolab no longer finds the phases of a test.

### Fitness

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| GET    | `/v1/me/baseline` | approved + `readiness` | The personal norm the morning score is compared with (query `date`) |
| GET    | `/v1/readiness/today` | approved + `readiness` | Readiness score of the day, its zone and its components (query `date`) |
| GET    | `/v1/readiness?from=&to=&components=` | approved + `readiness` | Readiness scores over a period of 366 days at most |
| GET    | `/v1/monitoring?from=&to=` | approved + `readiness.stability` | Stability of the week, day by day, over 366 days at most |

**Personal norm** (rules `FOR` in [docs/specs/06](docs/specs/06_forme.md)):

```json
{
  "protocol": "resting",
  "mean_rmssd": 48.2, "std_rmssd": 6.1, "mean_ln_rmssd": 3.87, "mean_hr": 54.3,
  "date": "2026-12-20", "window_days": 28, "min_measurements": 6, "measurement_count": 19,
  "first_date": "2026-11-22", "last_date": "2026-12-19",
  "ready": true
}
```

- **The reference of the score.** The measurements of the `window_days` days before `date`, this day excluded, for the primary protocol of the profile (the lying phase for the orthostatic test), `poor` ones left out. After a break longer than that, the norm is empty and the score goes back to 50.
- **Ready.** `ready` is `true` from `min_measurements` on: the 7th measurement is the first with a personal score. Without any measurement: `200` with `ready: false`, `measurement_count: 0` and `null` values. `std_rmssd` needs two measurements.
- **`date`** (query, optional) is the user's own day, sent by the site: the API does not know their time zone. Default: today in UTC. In the future → `422 future_date`.
- Values are not rounded. The period cannot be chosen: another norm would not be the score's.

**Readiness** — `GET /v1/readiness/today?date=2026-12-20`:

```json
{
  "date": "2026-12-20", "score": 73.2, "zone": "excellent_recovery",
  "quality": {"grade": "good", "artifact_pct": 0.8}, "personal": true,
  "protocol": "resting",
  "components": {"ln_rmssd": 73.0, "resting_hr": 69.4, "trend": 75.0, "dfa_alpha1": 80.0},
  "weights": {"ln_rmssd": 0.45, "resting_hr": 0.25, "trend": 0.2, "dfa_alpha1": 0.1},
  "last": null
}
```

- **Stored scores**, those of the primary protocol, never recomputed on reading. `zone` is a code (`excellent_recovery`, `good_recovery`, `normal`, `light_fatigue`, `high_fatigue`): the site writes the label and the advice.
- **`personal`** is `false` with fewer than 6 measurements in the 28 days before: the score is then 50 by default.
- **Day without a measurement**: `200` with `score: null`; `last` holds the most recent measurement before.
- **Components** are scores from 0 to 100 as well, not the measured quantities.
- **History**: `{"protocol", "zones", "weights", "items"}`. `items` has one point per measured day, oldest first; `components` is `null` without `components=true`. `zones` gives the lowest score of each zone, for the bands of the chart. `from` and `to` are required → `422 invalid_period`, `422 period_too_long`.

**Stability** — `GET /v1/monitoring?from=2026-12-01&to=2026-12-31`:

```json
{
  "protocol": "resting", "min_count_7d": 3, "min_band_count": 6,
  "items": [{
    "date": "2026-12-20", "ln_rmssd": 3.95,
    "mean_7d": 3.88, "cv_7d": 3.1, "count_7d": 6,
    "band": {"low": 3.8, "mean": 3.86, "high": 3.92}, "cv_threshold": 4.4,
    "state": "normal"
  }]
}
```

- **One point per measured day**, oldest first, for the primary protocol. `poor` measurements have none. Same rules for the period as the readiness history.
- **`state`** places the 7-day mean against the usual range (`band`): `coping` above, `normal` inside, `maladaptation` below, `overreaching_risk` below with a variation over `cv_threshold`. These are codes, not a diagnosis: the site writes the text.
- **Not enough measurements**: `state` is `null`, like the missing values. It takes `min_count_7d` measurements in the last 7 days and `min_band_count` in the 28 days before them: the 13th measurement when measuring every day.
- **Its own feature**, `readiness.stability`, to be opened besides `readiness`.

### Workouts

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| POST   | `/v1/workouts?allow_duplicate=` | approved + `training.sessions`, required agreements given | Record a workout → `201`, with its load |
| POST   | `/v1/workouts/load-preview` | approved + `training.sessions` | The load a workout would have. Nothing is recorded |
| GET    | `/v1/workouts?sport=&from=&to=&pending=&limit=&offset=` | approved + `training.sessions` | List, the most recent first (30 by default, 100 at most) |
| GET    | `/v1/workouts/{workout_id}` | approved + `training.sessions` | One workout, where its load comes from and what it changes |
| PATCH  | `/v1/workouts/{workout_id}` | approved + `training.sessions`, required agreements given | Change the fields sent; the load is computed again |
| DELETE | `/v1/workouts/{workout_id}` | approved + `training.sessions` | Delete → `204` |

| Field | Values |
|---|---|
| `date` | Required. From 2000-01-01, not in the future |
| `sport` | Required. A code of [`/v1/reference/sports`](#reference-lists) |
| `duration_min` | Required. Over 0, up to 1440 |
| `hr_mean` | 30–250 bpm, or `null` |
| `rpe` | Perceived effort, whole number 0–10, or `null` |
| `notes` | 1000 characters, line breaks allowed, or `null` |

```json
{
  "id": "…", "date": "2027-01-04", "sport": "running", "duration_min": 60.0,
  "hr_mean": 142.0, "rpe": null, "notes": null,
  "load": null, "load_method": "rpe", "missing": ["rpe"],
  "source": "manual", "start_time": null, "created_at": "2027-01-04T18:02:11Z"
}
```

- **Load** (rules `ENT` in [docs/specs/07](docs/specs/07_entrainement.md)). Computed by cardiolab with the load method of the profile, never received. No profile → `409 profile_required`.
- **Pending.** Without the data the method needs, `load` is `null` and `missing` lists the codes: `readiness` (measurement of the day, method `hrv`), `hr_mean`, `hr_max`, `hr_rest` (`banister`, the last two from the profile: an estimated HRmax is not used), `rpe`, `duration_min`. With `hrv`, importing the measurement of the day computes the load.
- **Duplicates.** Same date, sport and duration → `409 workout_exists`, with the recorded one in `workout`. Send again with `allow_duplicate=true` once the user has confirmed.
- **PATCH.** `null` clears `hr_mean`, `rpe` or `notes`, never the required fields.
- **Detail.** `GET /v1/workouts/{workout_id}` adds three parts, each of which may be `null`:

```json
{
  "load_explanation": {
    "method": "banister", "load": 68.0, "matches_load": true,
    "inputs": {"duration_min": 52.0, "hr_mean": 125.0, "hr_max": 185.0, "hr_rest": 56.0},
    "missing": [], "load_factor": null,
    "hr_reserve_share": 0.53, "sex_coefficient": 1.67, "sex_assumed": false
  },
  "effect": {
    "before": {"atl": 19.0, "ctl": 31.6, "tsb": 12.6, "form_pct": 39.9, "zone": "fresh_detraining"},
    "after": {"atl": 28.1, "ctl": 33.2, "tsb": 5.2, "form_pct": 15.5, "zone": "optimal"}
  },
  "readiness": {
    "day": {"date": "2026-08-25", "score": 66.0, "zone": "excellent_recovery", "personal": true},
    "next_day": null
  }
}
```

  - `load_explanation`: computed with the current profile and score. `matches_load` is `false` when the recorded `load` came from other values. `null` without a profile.
  - `effect`: the same day without, then with the workout. `null` while it is pending.
  - `readiness`: scores of that morning and of the very next one, `null` without a measurement. The whole part is `null` if the feature `readiness` is off.

### Training load

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| GET    | `/v1/training-load?from=&to=` | approved + `training.sessions` | Load, fatigue, fitness and freshness, day by day, over 366 days at most |
| GET    | `/v1/training-load/summary?date=` | approved + `training.sessions` | State of a day, trend, totals of the last 7 days |
| GET    | `/v1/training-load/weekly?from=&to=` | approved + `training.sessions` | Totals per week, overall and per sport |

Rules `ENT` in [docs/specs/07](docs/specs/07_entrainement.md). Everything is computed by cardiolab when it is read, from the whole history, and is not rounded.

```json
{
  "date": "2027-01-04", "load_method": "rpe",
  "state": {
    "date": "2027-01-04", "load": 300.0, "atl": 161.2, "ctl": 129.7, "tsb": -31.5,
    "form_pct": -24.3, "zone": "neutral"
  },
  "ctl_trend": "increasing", "history_days": 60, "min_history_days": 42,
  "last_7_days": {"load": 1200.0, "duration_min": 240.0, "sessions": 4, "pending": 0}
}
```

- **State of a day**: `load`, `atl` (fatigue), `ctl` (fitness), `tsb` (freshness, `ctl` - `atl`), `form_pct` (`tsb` in % of `ctl`) and its `zone`: `fresh_detraining`, `optimal`, `neutral`, `accumulated_fatigue`, `overload`. `form_pct` and `zone` are `null` during the first 42 days of the history.
- **Curves**: `{"load_method", "zones", "items"}`, one state per day, rest days included, from the first workout up to `to`. `zones` gives the value each zone is above (`null` for the lowest).
- **Summary**: `date` is the user's own day, today in UTC by default. Without any workout, `state` is `null`; `ctl_trend` is `null` under 8 days of history.
- **Weeks**: `{"load_method", "items"}`, each with `week_start` (Monday), `week_end`, `total` and `by_sport`. The weeks of `from` and `to` are complete.
- **Pending workouts** count in `duration_min` and `sessions`, not in the loads: the curves are then too low.
- `to` or `date` in the future → `422 future_date`.

### Calendar

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| GET    | `/v1/calendar?from=&to=` | approved | Measured mornings and workouts, day by day, over 366 days at most |

```json
{
  "regularity": {"measured_days": 11, "counted_days": 14, "measured_pct": 78.57142857142857},
  "days": [{
    "date": "2027-01-04", "measurements": ["resting"], "score": 62.4, "zone": "good_recovery",
    "workouts": [{"id": "…", "sport": "running", "duration_min": 60.0, "load": 300.0}]
  }]
}
```

- **Days**: all those of the period, empty ones included. `score` is that of the primary protocol.
- **Regularity**: share of the measured mornings, whatever the protocol and the signal quality, counted from the very first measurement on. `measured_pct` is `null` without any.
- **Features**: none is required. `score` and `zone` are `null` if `readiness` is off, `workouts` is `null` if `training.sessions` is off.
- `to` in the future → `422 future_date`.

### Reference lists

| Method | Endpoint | Access | Description |
|--------|----------|--------|-------------|
| GET    | `/v1/reference/sports` | approved | Sports a workout can have, and their families |

Rules `ENT` in [docs/specs/07](docs/specs/07_entrainement.md). Extract:

```json
{
  "families": [{"code": "endurance", "label_fr": "Endurance", "label_en": "Endurance"}],
  "sports": [{
    "code": "running", "label_fr": "Course à pied", "label_en": "Running",
    "family": "endurance", "color": "#e74c3c"
  }]
}
```

- **The list of cardiolab**, in display order, `other` last. `code` is stable: it is the value to send with a workout.
- No personal data and no feature to open.

### Administration

These routes are reserved to **approved** accounts whose `accounts.role` is `admin`. No route returns health data: no measurement, score or HRV profile. Every change is recorded in the journal, in the same transaction as the change.

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET    | `/v1/admin/accounts?status=&q=&limit=&offset=` | List accounts, oldest first. `q` searches the display name and the start of the user id; e-mails stay in Keycloak. `limit` is 1–200 (default 50) |
| GET    | `/v1/admin/accounts/{user_id}` | One account, with who last changed its status and its answers to the beta survey (`beta_survey`, or `null`) |
| POST   | `/v1/admin/accounts/{user_id}/approve` · `/reject` · `/suspend` · `/reactivate` | Change the status. `/reject` and `/suspend` also end the user's Keycloak sessions (`sessions_revoked`) |
| POST   | `/v1/admin/accounts/bulk` | `{"ids": [...], "action": "approve"}` with 1–100 ids. Each account is processed independently, with one result per id |
| DELETE | `/v1/admin/accounts/{user_id}` | Delete an account, its data and its login → `204`. `404` if nothing exists for this id; on one's own account → `409 own_account`; on another administrator → `409 admin_account`, nothing deleted |
| GET    | `/v1/admin/features` | Every feature, with its state, label, `requires`, `locked` and per-account overrides |
| PUT    | `/v1/admin/features/{key}` | Set the state: `{"state": "off" \| "admin" \| "beta" \| "all"}`. It applies from the next request |
| PUT    | `/v1/admin/features/{key}/overrides/{user_id}` | `{"enabled": true \| false}`: open or close a feature for one account |
| DELETE | `/v1/admin/features/{key}/overrides/{user_id}` | Remove the override → `204`. Safe to repeat |
| GET    | `/v1/admin/settings/registration` | Registration setting, places taken (`occupied`: every status but `rejected`) and the effective state, as the site shows it |
| PUT    | `/v1/admin/settings/registration` | Replace the whole setting: `{"open": true, "closes_at": "2026-12-31T23:00:00Z" \| null, "max_accounts": 100 \| null, "approval_mode": "manual" \| "auto"}`. Every field is required; `closes_at` needs a time zone |
| GET    | `/v1/admin/waitlist` | Waiting list: `count`, `retention_days` and the addresses (`email`, `consent_at`, `notified_at`), oldest first |
| DELETE | `/v1/admin/waitlist/{email}` | Delete one address (e.g. asked by e-mail) → `204`; `404 not_found` if it is not listed |
| POST   | `/v1/admin/waitlist/notify` | Only while registration is open: e-mail every address, then delete it → `202 {"queued": n}`. Closed or full → `409 registration_closed` / `registration_full`; no SMTP → `503 mailer_unavailable` |
| GET    | `/v1/admin/audit?action=&limit=&offset=` | The journal, newest first (`account.*`, `feature.*`, `registration.update`, `waitlist.*`) |

Allowed status transitions are below. Anything else answers `409 invalid_transition`. An administrator cannot change their own status (`409 own_account`), nor the status of another administrator (`409 admin_account`, whatever its status): the role is removed first, with `set-role`, from the command line.

```
pending ──approve──► approved ──suspend──► suspended
   │                     ▲                      │
   └──reject──► rejected  └──────reactivate─────┘
```

**Ending sessions.** On `reject` and `suspend`, the API also logs the user out of Keycloak, so their refresh token stops working. `sessions_revoked` is `true` if Keycloak confirmed it and `false` if the call failed. The status change is kept either way, since the API reads the status on every request. Only an access token already issued stays valid, until it expires (5 minutes at most).

### Public

No token. Rate limited per client address (`PUBLIC_RATE_LIMIT_PER_MINUTE`, `429 rate_limited` with `Retry-After`).

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET    | `/v1/public/registration` | `{"open": true, "reason": null, "closes_at": "…" \| null}`, or `{"open": false, "reason": "closed" \| "full", "closes_at": null}`. The number of places is never given |
| POST   | `/v1/public/waitlist` | `{"email": "…", "consent": true}` (a plain address: no name, brackets, quotes or second address → `422`) while registration is closed or full → `202 {"status": "accepted"}`, the same for a new or a known address. Open → `409 registration_open` |

### Errors

Business errors have the shape `{"detail": {"code": "...", "message": "..."}}`. The front decides what to do from `detail.code`.

| Situation | HTTP status | `detail.code` |
|---|---|---|
| Missing, invalid or expired token | 401 | — |
| No account, and the Keycloak user is deleted or disabled | 403 | `account_missing` |
| First call with an unverified e-mail | 403 | `email_not_verified` |
| First call while registration is closed (switch off or closing date past), or full | 403 | `registration_closed`, `registration_full` |
| Account status not allowed on this route | 403 | `account_pending`, `account_rejected`, `account_suspended` |
| Not an administrator | 403 | `admin_only` |
| Feature switched off for this account | 403 | `feature_disabled` |
| Writing health data without one of the required agreements | 403 | `consent_required` (+ `consent_type`) |
| Not found (`/v1/admin`) | 404 | `account_not_found`, `feature_not_found`, `not_found` (waiting list) |
| Measurement that does not exist, or of another user; measurement without stored RR intervals (chart series) | 404 | `measurement_not_found`, `raw_data_missing` |
| Status change not allowed, on one's own account, or on another administrator | 409 | `invalid_transition` (+ `current_status`), `own_account`, `admin_account` |
| Workout that does not exist, or of another user | 404 | `workout_not_found` |
| Recording or changing a workout, or previewing its load, without a sports profile | 409 | `profile_required` |
| Recording the same workout twice (date, sport, duration), or importing one already entered by hand (date, sport), without `allow_duplicate` | 409 | `workout_exists` (+ `workout`) |
| Importing the file of a workout twice | 409 | `workout_already_imported` (+ `workout`) |
| Profile change that would alter existing training loads, without `recalculate` | 409 | `recalculation_required` (+ `workouts`) |
| Uploaded file over `IMPORT_MAX_SIZE_MB`, or FIT file over 1 MB | 413 | `file_too_large` (+ `max_size_mb`) |
| `Host` header not in `ALLOWED_HOSTS` | 400 | `invalid_host` |
| Request body over 64 KB, outside `/v1/imports` | 413 | `request_too_large` (+ `max_size_kb`) |
| Importing a measurement for a day that has one, without `replace` | 409 | `measurement_exists` (+ `measurement`) |
| Importing, or recording a workout, with a future date; training load or calendar up to a future date; recording under 1 minute; orthostatic test without its two phases; signal that is not a heart rhythm | 422 | `future_date`, `recording_too_short`, `phases_not_detected`, `unusable_signal` |
| File of an unknown or unsupported format; empty or damaged; without RR intervals; too long; workout sent as a measurement | 422 | `unsupported_format`, `unreadable_file`, `no_rr_intervals`, `recording_too_long`, `workout_not_supported` |
| Measurements, workouts, readiness, stability, training load and calendar: `from` after `to`; readiness, stability, training load or calendar over more than 366 days; phase asked for a resting measurement or a series over time | 422 | `invalid_period`, `period_too_long`, `phase_not_available` |
| Deleting the only approved administrator | 409 | `last_admin` |
| Withdrawing a required agreement (`age_18`, `terms`, `health_data`) | 409 | `use_account_deletion` |
| Switching off, or overriding, a locked feature | 409 | `feature_locked` |
| Joining the waiting list while registration is open | 409 | `registration_open` |
| Notifying the waiting list while registration is closed or full | 409 | `registration_closed`, `registration_full` |
| Invalid body or parameter (standard validation format, see below) | 422 | — |
| Too many calls to a public route | 429 | `rate_limited` |
| Consent for a document version that is not in force | 422 | `consent_version_mismatch` |
| Beta survey: answers for a version that is not in force | 422 | `survey_version_mismatch` |
| Beta survey: answers not matching the questions (standard validation format, under `body.answers`) | 422 | — |
| Data deleted but not the Keycloak user (call again) | 502 | `auth_deletion_failed` |
| Keycloak's public keys unreachable, or Keycloak not configured | 503 | `auth_unavailable` |
| Keycloak's admin API unreachable or not configured | 503 | `auth_admin_unavailable` |
| Consent document versions not configured | 503 | `consent_versions_unavailable` |
| Survey version not configured, or unknown to the API | 503 | `survey_unavailable` |
| No SMTP settings when notifying the waiting list | 503 | `mailer_unavailable` |
| Another FIT file being read for more than 10 s (`Retry-After`) | 503 | `import_busy` |
| Database unreachable | 503 | — |

**Standard validation format.** An invalid body or parameter answers `422` with `{"detail": [{"type", "loc", "msg", "ctx"}]}`, one item per error: `loc` is the place of the field (`["body", "weight_kg"]`), `ctx` gives the limits of the schema only (`{"le": 300}`, `{"max_length": 50}`) and is left out without them. The value sent is never repeated, as it may be health data, and nothing is logged (`app/validation.py`). `NaN` and `Infinity` are refused like any invalid value.

**Limits and headers.** A request body is read up to 64 KB, outside `/v1/imports` which has its own limits; over it, `413 request_too_large`, also for a body sent in chunks (`app/http_guard.py`). Every response, errors included, carries `Cache-Control: no-store` (no copy of health data in a browser or proxy cache), `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. The image starts uvicorn with `--no-server-header`.

### Account deletion

This implements the right to erasure (GDPR art. 17). `DELETE /v1/me` (by the user) and `DELETE /v1/admin/accounts/{user_id}` (by an administrator) delete, in this order:

1. All the user's cardiolab data (measurements, sessions, HRV profile), in one transaction.
2. The `accounts` row. The user's consents, beta survey answers and feature overrides go with it (`ON DELETE CASCADE`). An `account.delete` journal entry records:
   - who deleted it (`by`: `self` or `admin`);
   - whether an account existed;
   - the number of health rows deleted.

   It contains no name and no e-mail.
3. The Keycloak user, so their login and sessions disappear.

Each step does nothing when its data is already gone, so the call is safe to repeat.

- **If step 3 fails**, the route answers `502 auth_deletion_failed`. Calling again finishes the job: `DELETE /v1/me` only needs a valid token, not an account.
- **The only approved administrator** cannot be deleted (`409 last_admin`).
- **A token issued before the deletion** stays valid until it expires, but every route answers `403 account_missing`, because the first-call check refuses to recreate the account.

### E-mails

Keycloak sends the identity e-mails (address verification, forgotten password). The API sends the others, after the response (FastAPI background tasks):

| When | E-mail (French) | To |
|---|---|---|
| An administrator approves an account (single or bulk) | « Votre compte cardioanalysis est ouvert » | the user |
| An administrator rejects an account (single or bulk) | « Votre demande d'accès à la bêta » | the user |
| A new `pending` account is created at its first call (manual approval) | « Nouvelle demande d'accès à la bêta : <name> » | `MAIL_ADMIN_TO` |
| A new account is created `approved` at its first call (automatic approval) | « Votre compte cardioanalysis est ouvert » | the user |
| | « Nouveau compte bêta ouvert : <name> » | `MAIL_ADMIN_TO` |
| An administrator notifies the waiting list | « Les inscriptions à la bêta cardioanalysis sont ouvertes » | each address of the list |

- **The user's address is never stored.** It is read from Keycloak at the moment of sending. The only stored addresses are those of the [waiting list](#waiting-list), deleted once told.
- **One e-mail per recipient.** Each one has a text part and an HTML part, a `Reply-To` (`MAIL_REPLY_TO`) and `Auto-Submitted: auto-generated`.
- **A failed e-mail never cancels the action.** It is logged with its kind and error type only: no address, no user id.
- **Without SMTP settings, nothing is sent.** Tests always use an in-memory fake mailer.
- **Local development.** The local stack's Mailpit catches every e-mail (`SMTP_HOST=127.0.0.1`, `SMTP_PORT=1025`, `SMTP_SECURITY=none`); read them on `http://localhost:8025`.

### Registration periods

The beta opens for periods, with a cap on accounts. The setting is one value of `app_settings` (`registration`), changed with `PUT /v1/admin/settings/registration` and journaled (`registration.update`). It applies from the next first call:

- **Closed** when the switch is off or the closing date (`closes_at`) is past. The site then offers the waiting list.
- **Full** when the accounts holding a place reach `max_accounts`. Every status holds a place except `rejected`: a refusal frees it.
- **Approval**: `manual` (default) creates `pending` accounts that an administrator approves; `auto` creates them `approved`, the e-mail being already verified. The cap applies in both modes.
- **Closed by default.** Until an administrator opens it, no new account is created. Existing accounts are never affected.
- **The API is the barrier.** Keycloak's own registration switch is handled by hand, alongside. Whatever Keycloak lets through, the API refuses the account at the first call while registration is closed or full. The Keycloak identity is kept: the same user gets an account at their next call after a reopening.
- **The cap holds under concurrency.** Places are counted in the same transaction as the creation, under a lock shared by every capped creation: two users cannot both take the last place.
- **Unreadable setting = closed.** A missing or malformed value never opens registration.

### Waiting list

While registration is closed or full, the site offers to leave an e-mail address (`POST /v1/public/waitlist`, with `consent: true`). No account is created.

- **No enumeration.** The answer is the same `202` whether the address is new or already listed. Asking again renews the consent. Addresses are stored trimmed and in lower case.
- **Telling the list.** Once registration is open again, an administrator calls `POST /v1/admin/waitlist/notify`. The addresses are claimed in one transaction and journaled as a count (`waitlist.notify`). The e-mails leave after the response, and each address is deleted as soon as its e-mail has left. An address whose e-mail failed stays for the next notify. Calling notify again meanwhile sends nothing twice; a claim interrupted by a crash is retried after an hour.
- **Minimisation.** An address never notified is deleted after `WAITLIST_RETENTION_DAYS` (365 by default), checked whenever the list is read or written. An administrator can delete one address on request (`waitlist.delete`). No address appears in the logs or the journal.
- **Abuse.** The route shares the public rate limit, and the list is capped (`WAITLIST_MAX_ENTRIES`). There is no confirmation e-mail: someone listing another person's address causes at most one e-mail, at the reopening.

### Consents

Agreements are dated and versioned, as proof of consent (GDPR art. 7.1). There are five documents:
- **required**: `age_18`, `terms`, `health_data`;
- **optional**: `contact`, `newsletter`.

Rules:
- **Append only.** Each change adds a row with `version`, `granted`, `recorded_at` (server time) and `source` (`signup`, `profile` or `reconsent`). A database trigger refuses any update. The current state of a document is its latest row; a document never answered shows `granted: null`.
- **Version in force.** The `consent_versions` setting (table `app_settings`) gives the current version of each document, and only that version can be agreed to (`422 consent_version_mismatch` otherwise). This way, a page showing an old text cannot record an agreement to it. When a document gets a new version, earlier answers show `up_to_date: false`, and agreeing again is recorded as a `reconsent`.
- **Needed to record.** Routes that write health data need the three required agreements, whatever their version (`403 consent_required` otherwise). Reading, and deleting the account, never do.
- **Withdrawal.** `contact` and `newsletter` can be withdrawn at any time. Withdrawing a required agreement answers `409 use_account_deletion`: the service cannot be used without it, so the front offers account deletion instead.
- **No-ops.** Sending the current state again writes nothing.
- **Restricted accounts.** Rejected and suspended accounts can read their agreements but not change them.

Until a route exists to administer settings, a version is changed in SQL:

```sql
UPDATE cardioanalysis.app_settings
SET value = jsonb_set(value, '{terms}', '"2027-03"'), updated_at = now()
WHERE key = 'consent_versions';
```

### Beta survey

At sign-up, after the e-mail is verified, the front offers a short optional survey, so the beta testers are better known (statistics, always aggregated). It has **no health question** and is stored apart from the account (GDPR art. 5, data minimisation).

- **Versioned questions.** Each survey version has its own model in `app/services/beta_survey.py`; the `survey_version` setting (table `app_settings`) names the version shown to the users. Answers are only accepted for that version (`422 survey_version_mismatch` otherwise) and are checked against its questions: unknown question, unknown choice or broken rule → `422`.
- **Every question is optional.** `{}` is valid; unanswered questions are not stored.
- **Codes, not wording.** Answers are stable codes (`"running"`, `"under_2"`…): the front owns the wording, the statistics count the codes.
- **One answer set per user.** `PUT` creates or replaces it (`submitted_at` is kept, `updated_at` is set); `DELETE` removes it.
- **Who sees it.** The user, while `pending` or `approved`, and administrators in the account detail. `GET /v1/me` never returns it.

Questions of version `2026-12`:

| Field | Question | Codes |
|---|---|---|
| `source` | How did you hear of cardioanalysis? (one choice) | `linkedin`, `strava`, `club_or_coach`, `word_of_mouth`, `other_social_network`, `other` |
| `source_other` | Free text, only with `other` | 1–50 printable characters |
| `sports` | Sports practised (several choices) | `running`, `trail`, `cycling`, `swimming`, `triathlon`, `strength`, `team_sports`, `cross_country_skiing`, `other` |
| `weekly_hours` | Training hours per week | `under_2`, `2_to_5`, `5_to_10`, `over_10` |
| `practice` | Practice | `leisure`, `amateur_competition`, `elite` |
| `sensors` | Sensors owned (several choices, `none` alone) | `chest_strap`, `sports_watch`, `ring_or_band`, `none` |
| `hrv_tracking` | Do you already measure your HRV? | `never`, `sometimes`, `every_morning` |
| `hrv_app` | Free text, only with `sometimes` or `every_morning` | 1–50 printable characters |
| `goals` | What do you expect most? (two choices at most) | `recovery`, `training_load`, `progress`, `overtraining`, `body_awareness`, `curiosity` |

To publish new questions: add a model for the new version, deploy, then change the setting (`UPDATE cardioanalysis.app_settings SET value = '"2027-06"', updated_at = now() WHERE key = 'survey_version';`). Earlier answers then show `up_to_date: false`.

### Features

Features can be switched on and off without a deployment, globally or for a single account. Each feature has a **state**:

| State | Who can use it |
|---|---|
| `off` | nobody |
| `admin` | administrators only, to try it on real data before release |
| `beta` | every approved account; the front shows a beta badge |
| `all` | every approved account |

Rules:
- **Overrides.** A per-account override takes precedence over the state. Use it to open a feature to one tester, or to close it for one account.
- **Immediate effect.** The state is read on every request, so switching a feature off applies at once.
- **Unknown keys** count as `off`.
- **Locked features.** A locked feature always stays `all` and takes no override. `data.export` (personal data export, GDPR art. 20) is locked: it can never be switched off, either through the API (`409 feature_locked`) or in SQL (a database constraint blocks it).
- **Safety.** Administration routes and the account and GDPR routes (`/v1/me`, consents, beta survey, deletion) never depend on a feature. Switching every feature off therefore cannot lock an administrator out, and a test enforces this rule.

The initial list follows the site's menu (`readiness`, `training.*`, `tests.*`, `import.*`, `data.export`…). Every feature starts `off`, except `data.export`. A new feature is added by a migration, opened as `admin` first, then switched to `beta` or `all`.


## Database and migrations

| Table | Created by | Content |
|---|---|---|
| `accounts` | `A001` | One application account per Keycloak user: status, role, display name |
| `audit_log` | `A002` | Administration journal (append only) |
| `app_settings` | `A003` | Settings, with one JSON value per key (`consent_versions`…) |
| `consents` | `A004` | History of agreements (append only) |
| `features`, `feature_overrides` | `A005` | Feature flags and per-account overrides |
| `beta_survey_responses` | `A006` | Beta survey answers, one row per user (+ `survey_version` setting) |
| — | `A007` | `registration` setting (closed by default, manual approval): see [Registration periods](#registration-periods) |
| `waitlist` | `A008` | Waiting list: address, consent date, sending in progress. See [Waiting list](#waiting-list) |
| — | `A009` | Removes the `import.garmin_csv` feature: Garmin CSV files are read under `import.polar` |
| `api_schema_migrations` | migration runner | Applied API migrations, with their checksums |
| `hrv_*`, `user_profiles`, `schema_migrations` | cardiolab | Health data and cardiolab's own migrations |

The API's tables are versioned by the SQL files in [`app/migrations/`](app/migrations/); the rules are in that folder's README.

```bash
uv run python -m app.migrate --status      # list applied / pending migrations, changes nothing
uv run python -m app.migrate               # apply pending migrations with the application role
uv run python -m app.migrate --all         # also privileged ones, with a single role: disposable databases only (CI)
```

- Each migration runs in its own transaction. If one fails, it is rolled back and the command exits with code 1.
- Applied migrations are recorded with a checksum, so editing an applied migration stops the next run. Write a new migration instead.
- A migration that needs an administrator role (`*.privileged.sql`) is applied only with `--privileged`, never by the application role. There are none today.
- With Docker: `docker run --rm --env-file .env.docker cardioanalysis-api python -m app.migrate`.

cardiolab's tables have their own migrations, shipped in the package. Apply them on a new database and after each cardiolab upgrade:

```bash
uv run python -c "from app.services.db import get_repository
with get_repository() as repo: print(repo.run_migrations() or 'up to date')"
```

When a cardiolab release changes how a protocol is computed, its CHANGELOG says so: recompute the stored sessions from their RR intervals, API stopped, for every account. Use `dry_run=True` first to see the count without writing; the command prints counts only, no user id:

```bash
uv run python - <<'EOF'
from contextlib import closing
from cardiolab.database import reprocess_sessions
from app.services.accounts import AccountRepository
from app.services.db import get_connection, get_repository
with closing(get_connection()) as conn:
    users = [a.user_id for a in AccountRepository(conn).list_accounts()]
with get_repository() as repo:
    reports = [reprocess_sessions(repo, u, protocol="orthostatic", dry_run=False) for u in users]
print(f"{len(users)} accounts, {sum(len(r.sessions) for r in reports)} sessions reprocessed")
EOF
```


## Tests

| Kind | Files | Needs | Run by |
|---|---|---|---|
| **Unit** | `tests/test_*.py` | Nothing external (see below) | `uv run pytest`, CI |
| **Integration** (marker `integration`) | `tests/test_*_integration.py` | PostgreSQL (`DB_*_TEST`) | `uv run pytest`, CI (disposable Postgres) |
| **End-to-end** (marker `keycloak`) | `tests/test_keycloak_integration.py` | PostgreSQL and a real Keycloak | `uv run pytest -m keycloak` only |

```bash
uv run pytest                                    # unit + integration
uv run pytest -m "not integration and not keycloak"   # unit only, no database
uv run pytest -m keycloak                        # end-to-end, with the real Keycloak
uv run pytest --cov --cov-report=term-missing    # coverage on app/ (minimum 80 %)
```

- **Unit tests need nothing external.** They use:
  - in-memory fakes of the repositories (`tests/fakes.py`);
  - tokens signed with a throwaway RSA key and checked against a fake JWKS (`tests/tokens.py`);
  - a fake Keycloak admin API.
- **Fakes apply the real rules.** Business rules are pure functions, shared by the real repositories and their fakes.
- **Integration tests never touch real tables.** Each test builds isolated `_cardioanalysis_test_*` tables from the real migration files, then drops them.
- **End-to-end tests** create throwaway Keycloak users (random id, `@example.com` address) and delete them afterwards. They cover real access, ID and refresh tokens, the first call, deletion and session revocation.
- **Local stack.** `tests/conftest.py` starts the Postgres (and Keycloak, for `-m keycloak`) of the Docker Compose stack in `IDENTITY_DIR` when needed, and stops only what it started. In CI, a disposable Postgres service is used instead.


## Development

```bash
uv run ruff check .                        # lint, including security rules
uv run ruff format .                       # format
uv lock --check                            # check uv.lock matches pyproject.toml (as in CI)
uv add <package>                           # add a runtime dependency
uv add --dev <package>                     # add a dev tool
uv lock --upgrade-package <package> && uv sync   # upgrade one dependency
```

The development guide is in [docs/developpement/](docs/README.md#développement), in French: layers, writing a route, migrations, tests, workflow and decisions. In short:
- Code, docstrings (Google style), README and CHANGELOG are in English.
- The user always comes from the token.
- New business routes depend on `require_feature`; those recording health data also on `require_agreements`.
- Logs never contain a user id, e-mail, token or secret.


## CI/CD and Docker image

The GitLab pipeline uses the centralised `python-fastapi` component. On every push it runs:
- `uv sync --frozen`;
- Ruff (lint, format and security rules);
- the API migrations, then pytest with coverage, on a disposable PostgreSQL;
- a dependency audit and an SBOM;
- Dockerfile checks.

On `V-x.y.z` tags, which must match the version in `pyproject.toml`, the pipeline builds the image, scans it with Trivy and publishes it to `registry.gitlab.com/project-jmilon-devsecops/cardioanalysis/backend/cardioanalysis-api:<version>`.

To build and run it locally:

```bash
docker build -f build/Dockerfile -t cardioanalysis-api .
# docker run --env-file does not strip quotes: use an env file without quotes around values
docker run --rm -p 8001:8000 --env-file .env.docker cardioanalysis-api
```

The image runs as a non-root user, exposes a `HEALTHCHECK` on `/health` and embeds no `.env` file (see `.dockerignore`, at the root of the build context). It holds no pip: nothing can be installed in it once built.

### Behind a reverse proxy

The limit of the public routes counts calls per client address. The image starts uvicorn with `--proxy-headers`: uvicorn reads `X-Forwarded-For` from the right and keeps the first address that is not in `FORWARDED_ALLOW_IPS`. Set it to the address of the reverse proxy (an ingress, a load balancer), and make the proxy add the client's address to `X-Forwarded-For` or replace the header.

- **Too wide** (`*`, or a whole network the clients can reach): a client writes any address in `X-Forwarded-For` and escapes the limit.
- **Without the proxy** (the default `127.0.0.1,::1` when the proxy is elsewhere): every visitor has the proxy's address and they all share one limit.

`tests/test_forwarded.py` checks this behaviour of uvicorn.

At every deployment, also set:

- `ALLOWED_HOSTS` to the public name of the API: a request for another name (an address, a
  name pointed at the server by someone else) is refused with `400 invalid_host`;
- `CORS_ALLOWED_ORIGINS` to the address of the web site;
- `KEYCLOAK_ISSUER` in `https`; `KEYCLOAK_ALLOW_INSECURE_HTTP` stays unset;
- `API_DOCS_ENABLED` unset, unless the documentation must be public.


## Roadmap

| Version | Content |
|---------|---------|
| v0.1.0  | ✅ Project scaffold, `/health`, GitLab CI |
| v0.2.0  | ✅ Authentication (JWT verification, `/me`), Docker image, Python 3.13 and uv |
| v0.3.0  | ✅ **Accounts and beta**: `/v1` prefix and API migrations, move to Keycloak, accounts and statuses, administration and audit, account deletion, consents, feature flags, beta survey, e-mails, registration periods, waiting list |
| v0.4.0  | ✅ **Profile and import**: sports profile, two-step import (preview, then import) of resting measurements and orthostatic tests from RR text, CSV and Garmin FIT files, `/measurements` (list, detail, deletion, chart series), CORS, logs without client address |
| v0.4.1  | ✅ Fixes of the security campaign: validation errors without the value sent, limits on files and request bodies, security headers, image without pip |
| v0.5.0  | ✅ **Fitness**: personal norm, readiness (today and history), stability, CSV export of the measurements; hardening before deployment |
| v0.6.0  | **Training**: workouts, training load (ATL/CTL/TSB), calendar, sports reference |
| v0.7.0  | **GDPR and beta**: personal data export, purge after 30 days, versioned legal texts and consent renewal, beta statistics — **beta opening** |
| v0.8.0  | **Tests**: summaries, history and comparison for the cardiolab protocols (coherence, HRR, drift, VO2max...) |
| later   | Alerts, training zones, dashboard, sensors, paid plans |

See [CHANGELOG.md](CHANGELOG.md) for what each release contains.


## License

AGPLv3 — see [LICENCE](LICENCE).
