# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

**Upgrading from 0.5.0**: cardiolab 0.17.3 is required (`uv sync`). **Apply cardiolab's migration
V011 before starting the API** (command in the README, *Database and migrations*): without it, the
training sessions cannot be read. No reprocessing. Open the feature `training.sessions`.

### Added — calendar (#62)

* `GET /v1/calendar`: measured mornings, readiness and workouts of each day, and the share of
  measured mornings since the first measurement.

### Added — detail of a workout (#61)

* `GET /v1/workouts/{id}` explains the load (`load_explanation`), gives what the workout changes
  on its day (`effect`), and the readiness of that morning and of the next one (`readiness`).
* cardiolab 0.17.3: the duration of an imported workout no longer counts the pauses, and its mean
  heart rate is weighted by time, as the watch does.

### Added — training load (#13)

* `GET /v1/training-load`: load, fatigue (ATL), fitness (CTL) and freshness (TSB) of each day,
  with the zones of the chart.
* `GET /v1/training-load/summary`: state of a day, trend of the fitness, totals of the last 7 days.
* `GET /v1/training-load/weekly`: totals per week, overall and per sport.

### Added — import of a workout from a FIT file (#60)

* `POST /v1/imports/workout`: sport, duration and mean heart rate read from the file, which the
  user may correct. The same file is accepted once (`409 workout_already_imported`).
* The preview gives them in `workout`. **Changed**: `n_beats` is 0 and `quality` `null` for every
  workout, whose beats are no longer read; long ones (over 10,000 beats) are not refused any more,
  and a sport unknown to cardiolab is recognised as a workout.

### Changed — sports profile and training loads (#70)

* `PUT /v1/me/profile?recalculate=true`: the load method and the main measurement are no longer
  locked by the first workout. All the loads are computed again with the profile, in the same
  transaction.
* `409 recalculation_required` now means « existing loads would change »: it gives the number of
  `workouts` concerned, and also applies to `hr_max`, `hr_rest` and `sex`. Changes without effect
  on existing loads are saved directly, and complete the pending ones.

### Added — workouts (#59)

* `/v1/workouts`: create, list (sport, period, pending), read, change and delete one's workouts.
  The load is computed by cardiolab with the method of the profile; without the data it needs,
  it is `null` and `missing` says what to add.
* `POST /v1/workouts/load-preview`: the load a workout would have, nothing recorded.
* New error codes: `workout_not_found` (404), `workout_exists` and `profile_required` (409).

### Added — sports reference (#58)

* `GET /v1/reference/sports`: the sports of cardiolab and their families, in display order, with
  a stable code, French and English labels and a chart colour. Approved account, no feature to
  open.

## [0.5.0] - 2026-12-31

**Upgrading from 0.4.1**: no migration and no reprocessing. cardiolab 0.16.0 is required
(`uv sync`). Before starting:

* `KEYCLOAK_ISSUER` must use `https` outside the local machine, otherwise the API does not
  start; on a private network without HTTPS, set `KEYCLOAK_ALLOW_INSECURE_HTTP=true`;
* `/docs` is closed unless `API_DOCS_ENABLED=true`;
* set `ALLOWED_HOSTS` at every deployment;
* open the features `readiness` and `readiness.stability`, `off` by default.

### Added — Personal norm

* `GET /v1/me/baseline` (feature `readiness`): the norm the morning score is compared
  with — mean and standard deviation of RMSSD, mean lnRMSSD, mean heart rate, over the
  28 days before `date`, as the score does, for the primary protocol (lying phase for the
  orthostatic test), `poor` ones left out. `ready` from 6 measurements on: the 7th gets
  the first personal score. Rules `FOR-01` to `FOR-09` in `docs/specs/06_forme.md`
  (#11, #12).

### Added — Readiness scores

* `GET /v1/readiness/today`: the stored score of a day (query `date`), its zone, its
  quality and its four components with their weights; without a measurement that day,
  `score: null` and the last one before.
* `GET /v1/readiness?from=&to=&components=`: one point per measured day, over 366 days
  at most (`422 period_too_long`), with the bounds of the zones.
* `personal` tells a personal score from a neutral 50, given while there are fewer than
  6 measurements in the 28 days before. Rules `FOR-10` to `FOR-18` in
  `docs/specs/06_forme.md` (#12).

### Added — Stability

* `GET /v1/monitoring?from=&to=` (feature `readiness.stability`): for each measured day,
  mean and variation of lnRMSSD over 7 days, usual range and state, as computed by
  cardiolab. `state` is `null` while measurements are missing. Rules `FOR-19` to `FOR-24`
  in `docs/specs/06_forme.md` (#55).

### Added — CSV export

* `GET /v1/measurements/export.csv?protocol=&from=&to=`: every computed value, one file per
  protocol, one line per measurement, in the format a French spreadsheet opens directly.
  No cell can be read as a formula, and the file name identifies no one.
* CORS: the site can read `Content-Disposition`. Rules `IMP-56` to `IMP-60` in
  `docs/specs/05_import-et-mesures.md` (#56).

### Changed — cardiolab 0.16.0

* cardiolab 0.16.0 is required. It no longer installs matplotlib nor Pillow: the image is
  lighter, and `.pip-audit-ignore` (Pillow, GHSA-rr9w-vmjp-9cg9) is removed.
* Training loads are recomputed with `update_training_session(user_id, activity_id, …)`:
  a session can only be changed for its owner (#11).

### Security — Hardening before deployment

* `API_DOCS_ENABLED`: `/docs`, `/redoc` and `/openapi.json` are **off by default**
  (`404`); set `true` on the local machine. `app.openapi()` still works, for the
  generation of the front's types.
* `ALLOWED_HOSTS`: a `Host` header outside the list answers `400 invalid_host`;
  `/health` is exempt for the Docker and Kubernetes probes. Empty (default): no
  check; set it at every deployment.
* `KEYCLOAK_ISSUER` must use `https`, except on `localhost`, `127.0.0.1` and `::1`:
  otherwise the API refuses to start. `KEYCLOAK_ALLOW_INSECURE_HTTP=true` accepts it
  with a warning, for a private network without HTTPS only.
* bandit: `# nosec B310` on the Keycloak admin calls, whose scheme is checked (#54).

### Security — Administrator accounts

* No status change and no deletion from the administration on another
  administrator account, whatever its status: `409 admin_account`
  (`approve`, `reject`, `suspend`, `reactivate`, bulk actions and
  `DELETE /v1/admin/accounts/{user_id}`, checked before anything is erased).
  The role is removed first, from the command line (`set-role`), so a stolen
  administrator session cannot lock out or erase the other administrators.
  `DELETE /v1/me` is unchanged (#69).

### Changed — CI

* Shared pipeline 1.1.1 (`python-fastapi@1.1.1`): the jobs common to all languages (secret
  detection, Dockerfile check, image build, scan and publication) now come from
  `pipeline-commune-centralisee`. Same jobs, same inputs, no change in behaviour.

## [0.4.1] - 2026-12-22

**Upgrading from 0.4.0**: no migration and no reprocessing. cardiolab 0.15.0 is required
(`uv sync`). Behind a reverse proxy, set `FORWARDED_ALLOW_IPS` (see "Behind a reverse
proxy" in the README).

### Security — Accepted vulnerability

* `.pip-audit-ignore` accepts GHSA-rr9w-vmjp-9cg9 (Pillow, `ImageMath`), published on
  2026-12-22 with no fixed version: Pillow comes with matplotlib through cardiolab, and the
  API never reads an image nor calls `ImageMath`. The CI uses version 1.0.1 of the shared
  pipeline, which reads this file. To be removed as soon as a fixed Pillow is released.

### Security — Validation errors (#47)

* A `422` for an invalid body or parameter no longer repeats the value sent (`input`), and
  keeps only the limits of the schema in `ctx`. `NaN` and `Infinity` in a JSON body are
  refused with a `422` instead of an error `500`, and the body is never written to the log.
* The format stays the standard one (`type`, `loc`, `msg`): a client reading `loc` needs no
  change.

### Security — Cost of reading a file (#48)

* A file of more than 10,000 beats is refused in every format (`422 recording_too_long`),
  FIT files included, before the quality is computed. Text files already had this limit in
  lines.
* A request waits 10 s at most for the FIT reader, then answers `503 import_busy` with
  `Retry-After`, instead of holding a worker for as long as the other files take.
* cardiolab 0.15.0 (`cardiolab[garmin]>=0.15.0`): the beats of a FIT file are counted as
  soon as it is read, before any analysis (type, phases, quality), which frees the FIT reader
  sooner. Same answer (`422 recording_too_long`).

### Security — Trust given to the reverse proxy (#51)

* `FORWARDED_ALLOW_IPS` is documented (README, `.env.example`): only the proxy's address,
  never `*`, or a client could choose its address and escape the limit of the public routes.
  A test checks how uvicorn reads `X-Forwarded-For`.

### Security — Request limits and headers (#52)

* A request body over 64 KB is refused with `413 request_too_large` (`max_size_kb`), also
  when sent in chunks; the import routes keep their own limits. Before, a JSON body of
  50 MB was read whole.
* Every response carries `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` and
  `Referrer-Policy: no-referrer`. The image no longer answers `server: uvicorn`, and the
  `X-Process-Time` header, which gave the exact processing time of each request, is gone.
* The contact of the OpenAPI document and the author of the package give
  `contact@cardioanalysis.fr`.

### Security — No pip in the image (#53)

* The image no longer holds pip, nor the copy kept by `ensurepip`: they are not needed to run
  the API, and brought vulnerable packages (msgpack, setuptools, urllib3). uv is copied from
  its official image, at the version of the CI, instead of being installed with pip.
* The `Dockerfile` moves to `build/Dockerfile`; the build context stays the root of the
  project (`docker build -f build/Dockerfile .`).

### Security — Text typed by a person (#50)

* The display name, the free answers of the beta survey, the document versions and the
  admin filters (`q`, `action`, feature key) refuse control, invisible and direction
  characters (`422`): a NUL answered an error `500`, and a direction mark could disguise a
  name shown to administrators or in an e-mail. Accents, other scripts and emojis stay.
* The waiting list accepts a plain address only: no name, angle brackets, quotes, second
  address or address in brackets (`422`).

### Fixed — Damaged files in the preview (#49)

* cardiolab 0.14.1 (`cardiolab[garmin]>=0.14.1`): values above 10,000 ms are dropped when a
  file is read, as zero and negative ones already were. A file holding only such values
  answers `422 no_rr_intervals` (it answered `unreadable_file`).
* A correction of the artefacts that cardiolab cannot compute answers
  `422 unusable_signal` in the preview, as the import does, instead of an error `500`.
* No reprocessing needed.

## [0.4.0] - 2026-12-21

**Upgrading from 0.3.0**: apply the API migration `A009` (`python -m app.migrate`) and the
cardiolab migrations (`V008` to `V010`), then reprocess the stored orthostatic tests
(`reprocess_sessions`, protocol `orthostatic`, see "Changed — cardiolab 0.14.0"). The commands
are in the README, "Database and migrations".

### Changed — Required agreements

* Recording a measurement or the sports profile needs the **three** required agreements
  (`age_18`, `terms`, `health_data`), no longer `health_data` alone. `403 consent_required` gives
  the first missing one in `consent_type`. Existing accounts without them must agree first.
* `require_agreements` replaces `require_consent` (`app/dependencies.py`). A test checks that
  every route writing health data uses it.

### Changed — Local stack

* **`IDENTITY_DIR` has no default any more**: set it in `.env` to let the tests start your local
  PostgreSQL and Keycloak. Containers are found by service name, whatever the project name.

### Added — Import of an orthostatic test

* **`POST /v1/imports`** accepts `protocol=orthostatic`: one recording, lying then standing. The
  answer gives the readiness (lying phase, compared with the previous tests), the response to
  standing, the rise of the heart rate with its references, and the phases.
  `422 phases_not_detected` without a change of position or with a phase under 4 minutes.
* A resting measurement and an orthostatic test can share a day. The scores of the following
  tests, and the training loads when the test is the main measurement, are recomputed.
* The response is one schema per protocol, told apart by `protocol`.

### Added — Measurements: list, detail and deletion

* **`GET /v1/measurements`**: resting measurements and orthostatic tests, most recent first, with
  the summary of the import. Filters `protocol`, `from`, `to`; pages `limit` (30, at most 100) and
  `offset`; `total`. `422 invalid_period` when `from` is after `to`.
* **`GET /v1/measurements/{protocol}/{day}`**: the summary plus every computed value with its
  unit, for each phase of an orthostatic test, and the changes between the phases.
* **`DELETE /v1/measurements/{protocol}/{day}`**: deletes the results and the RR intervals →
  `204`. The following scores and their training loads are recomputed; the load of the deleted
  day is cleared until a new measurement of that day.
* Approved account only: no agreement or feature needed. Another user's measurement answers
  `404 measurement_not_found`.
* A user's imports and deletions are not recorded in the admin journal (test).

### Added — Garmin FIT files

* The preview and the import read **FIT activities** (`garmin_fit`) holding RR intervals, at rest
  or for an orthostatic test. Dependency `cardiolab[garmin]` 0.14.0 (`fitdecode`, which
  replaces `fitparse`), installed in the image.
* An activity with a sport is a workout: described by the preview, refused by the import
  (`422 workout_not_supported`). Without RR intervals: `422 no_rr_intervals`.
* FIT files: 1 MB at most, read one at a time; a damaged file answers `422 unreadable_file`.
* One feature per format: `import.polar` (text and CSV) and `import.garmin_fit`, checked from
  the first bytes of the file (`require_import_feature`, `check_feature`).

### Removed

* Feature `import.garmin_csv` (migration `A009`): a Garmin CSV has an RR column and is read under
  `import.polar`.

### Added — Chart series of a measurement

* **`GET /v1/measurements/{protocol}/{day}/series?kind=rr|hr|spectrum|poincare`**: the points of
  a chart, computed on demand from the stored RR intervals, with their units. The beats are those
  of the analysis (artefacts corrected): the band powers and SD1/SD2 of the detail are found
  again. Corrected beats are marked by their time.
* Orthostatic test: phase limits on the time axis; spectrum and Poincaré cloud of one phase
  (`phase=supine`, default, or `standing`).
* `404 raw_data_missing` without stored RR intervals; `422 phase_not_available`.

### Security — Server logs

* uvicorn's access lines keep the time, method, route template and status, but no client address
  and no value from the URL (user ids, measurement dates, query strings) (`app/access_log.py`).

### Fixed — Logs

* cardiolab's physiological warnings, which quote values of the recording, are no longer written
  to the logs.

### Added — Documentation

* **`docs/`** (in French): functional specifications with numbered rules, and a manual test page
  for each, run locally with throwaway accounts.
* **`docs/developpement/`**: development guide (layers, writing a route, authentication,
  migrations, local environment, tests, workflow, troubleshooting, decisions).

### Added — Import of a resting measurement

* **`POST /v1/imports`**: analyses a recording and stores its results and RR intervals, one
  measurement per day. An existing one is replaced only with `replace=true`
  (`409 measurement_exists` otherwise). Needs the required agreements.
* The scores of the following days, and the training loads built from them, are recomputed in the
  same transaction, with the same result as cardiolab's full reprocessing.
* `user_lock` (`app/services/db.py`): one change at a time to a user's health data.
* CORS: the `Location` header is readable by the site.

### Added — Import preview

* **`POST /v1/imports/preview`**: says what a recording file holds (format, suggested type, date,
  beats, duration, quality) without recording anything. Text and CSV files with RR intervals,
  feature `import.polar`. The file is erased as soon as it is read.
* **`IMPORT_MAX_SIZE_MB`** (default 10) and `app/uploads.py`: reading stops as soon as an upload
  passes the limit (`413 file_too_large`). Recordings over 10,000 lines are refused before any
  computation (`422 recording_too_long`).

### Added — Sports profile

* **`PUT /v1/me/profile`**: main measurement, load method and physical data, with plausible
  ranges. The main measurement and the load method are locked once training sessions exist
  (`409 recalculation_required`).
* **`GET /v1/me`**: the profile gains `load_method`, `hr_max_used` (estimated from the age when no
  HRmax is stored) and `hr_max_source`.
* Routes that write health data need agreements (`403 consent_required`), see above.

### Added — CORS

* **`CORS_ALLOWED_ORIGINS`** (`app/cors.py`): web sites allowed to call the API from a browser,
  empty by default (nothing changes). Error responses carry the CORS headers too, unexpected
  500 included, and `Retry-After` is readable. `*` or a malformed origin stops the start.

### Changed — cardiolab 0.14.0

* **cardiolab ≥ 0.14.0** (was 0.6.0): deletion of one measurement, recognition of recording
  files, spectrum and Poincaré data without matplotlib, bounded memory for long recordings, FIT
  files read with `fitdecode` and their CRC checked.
* The response to standing of the orthostatic tests is corrected: **reprocess the tests already
  stored** (`reprocess_sessions`, protocol `orthostatic`).
* Tests: account deletion is checked on every cardiolab user table, built from cardiolab's own
  migrations; the unit tests no longer need a running database.

## [0.3.0] - 2026-12-16

Content of milestone **V-0.3.0**: accounts and beta. Authentication moves from Supabase to
Keycloak.

**Upgrading from 0.2.0**: `/me` becomes `/v1/me`; the `SUPABASE_*` variables are replaced by
`KEYCLOAK_*`; the database needs `python -m app.migrate` (`A001` to `A008`), then a first
administrator (`python -m app.accounts create`). Registration is closed until an
administrator opens it.

### Changed — `/v1` prefix

* Business routes move under **`/v1`** (`GET /me` → `GET /v1/me`). `/health` stays at the root.

### Added — Database migrations of the API

* **`python -m app.migrate`** (`app/services/migrations.py`): applies the SQL files of
  `app/migrations/` (`A<nnn>__<description>.sql`) in order, one transaction each, recorded with
  a checksum in `api_schema_migrations`. An applied migration that was edited stops the run.
  `--status` changes nothing; `*.privileged.sql` files are only applied with `--privileged`.
* **`DB_SCHEMA`** (default `cardioanalysis`): application schema. The CI applies the
  migrations to its disposable PostgreSQL before the tests.

### Added — Accounts and access control

* **Migration `A001`**: `accounts` table, one row per user (status `pending` / `approved` /
  `rejected` / `suspended`, role `user` / `admin`, display name). Status and role are read on
  every request, never from the token: a change applies at once.
* **Dependencies** `get_account`, `require_status`, `require_admin`: `403 account_<status>`,
  `403 admin_only`. Errors have the shape `{"detail": {"code", "message"}}`.
* **`GET /v1/me`** returns the account; **`PATCH /v1/me`** changes the display name;
  **`POST /v1/me/onboarding/complete`** records the end of the welcome screens.
* **`python -m app.accounts`** (`create`, `set-role`, `list`): first administrator of an
  environment. No API route grants the admin role.

### Added — Administration and journal

* **Migration `A002`**: `audit_log` table, append only. Each change is journaled in its own
  transaction.
* **`/v1/admin/accounts`**: list (filter, search, pages), detail, `approve` / `reject` /
  `suspend` / `reactivate`, and `bulk` (1 to 100 accounts). Transition not allowed →
  `409 invalid_transition`; one's own account → `409 own_account`. No health data returned.
* **`GET /v1/admin/audit`**: the journal, newest first.

### Added — Account deletion (GDPR art. 17)

* **`DELETE /v1/me`** and **`DELETE /v1/admin/accounts/{user_id}`**: delete the cardiolab data,
  the account, then the login. Safe to repeat; a failure on the login → `502
  auth_deletion_failed` (call again). The only approved administrator cannot be deleted
  (`409 last_admin`).

### Changed — Authentication moves from Supabase Auth to Keycloak (K2)

* **`app/auth/`**: `get_current_user()` now verifies **RS256 access tokens issued by a
  Keycloak realm**. The realm's public keys are fetched from its JWKS endpoint and cached
  (`PyJWKClient`); an unknown key id triggers one rate-limited refetch (key rotation).
  Checked on every request: algorithm (RS256 only, which rules out HS256/`none` algorithm
  confusion), signature, `iss` (the realm), `aud` (`cardioanalysis-api`), `typ` = `Bearer`
  (ID and refresh tokens are refused), and the presence of `exp`, `iat`, `sub`.
  Keycloak unreachable or not configured → **503**, `detail.code` = `auth_unavailable`
  (instead of 401).
* **Configuration**: `KEYCLOAK_ISSUER` and `KEYCLOAK_AUDIENCE` replace `SUPABASE_JWT_SECRET`
  (removed).
* **`GET /v1/me`**: the top-level `role` field (always `authenticated`, copied from the
  Supabase token) is removed; the role is `account.role`, read from the database.
* **Dependency**: `pyjwt[crypto]` (adds `cryptography`, needed for RS256).

### Added — Account at the first call and Keycloak administration (K3)

* **First call** (`app/services/first_login.py`, `get_account`): a user without an account
  is checked once with Keycloak's admin API (exists, enabled, email verified), then gets a
  `pending` account named after their Keycloak first name (`Utilisateur` by default),
  recorded in the journal (`account.create`, source `first_login`). `INSERT … ON CONFLICT
  DO NOTHING`: two simultaneous first calls create one account. The email is not copied.
  User deleted or disabled → `403 account_missing` (an old token cannot recreate a deleted
  account); email not verified → **`403 email_not_verified`**; admin API unreachable →
  `503 auth_admin_unavailable`.
* **`app/services/keycloak_admin.py`**: Keycloak admin API client (`get_user`,
  `delete_user`, `logout`) authenticated as the service account `cardioanalysis-admin`
  (`client_credentials`, `manage-users` only). Its token is cached until 30 s before expiry
  and renewed once on a 401; the secret is never logged.
* **Suspension and rejection end the Keycloak sessions**: `POST …/suspend`, `…/reject` and
  the bulk route log the user out of Keycloak. New field **`sessions_revoked`** (`true` /
  `false`, `null` for other actions); the status change is kept if the logout fails.

### Changed — Account deletion uses Keycloak (K3)

* Step 3 of the erasure now deletes the **Keycloak user** instead of the Supabase Auth user
  (GoTrue client removed). Same errors: `502 auth_deletion_failed` (call again),
  `503 auth_admin_unavailable`.
* **Configuration**: `KEYCLOAK_ADMIN_CLIENT_ID` (default `cardioanalysis-admin`) and
  `KEYCLOAK_ADMIN_CLIENT_SECRET` replace `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY`
  (removed): the API no longer depends on Supabase.

### Added — Consents (#29)

* **Migrations `A003__app_settings.sql`** (settings table, one JSON value per key, with the
  `consent_versions` setting: version in force of each document, `2026-12` for now) and
  **`A004__consents.sql`** (append-only history of agreements: a trigger refuses any
  `UPDATE`; rows deleted with the account by `ON DELETE CASCADE`).
* **`GET /v1/me/consents`** (any status): current state of the five documents (`age_18`,
  `terms`, `health_data` required; `contact`, `newsletter` optional) with `up_to_date`, and
  the full history, newest first.
* **`POST /v1/me/consents`** (pending, approved): `{type, granted, version}`. A change adds a
  row dated by the server (`source` `profile`, or `reconsent` for a new version of the
  document); repeating the current state writes nothing. Errors: `409 use_account_deletion`
  (withdrawing a required agreement), `422 consent_version_mismatch` (version not in force),
  `503 consent_versions_unavailable` (setting missing).
* Tests: `tests/test_consents.py` (rules and routes, in-memory fakes) and
  `tests/test_consents_integration.py` (append only, trigger, order, cascade).

### Added — Features (#23)

* **Migration `A005__features.sql`**: tables `features` (key, label, state `off` / `admin` /
  `beta` / `all`, `requires`, `locked`) and `feature_overrides` (per-account `enabled`,
  deleted with the account or the feature by `ON DELETE CASCADE`). Seeded with the site's
  menu, every feature `off` except **`data.export`** (`all`, locked). A database constraint
  keeps a locked feature `all`.
* **Access rule** (`app/services/features.py`, `is_enabled`): locked → open; account not
  approved → closed; per-account override → wins; `admin` → administrators only; `beta` and
  `all` → every approved account. An unknown key counts as `off`.
* **`require_feature(key)`** dependency (`app/dependencies.py`) for business routes:
  `403 feature_disabled` when the feature is closed for the account. A test checks that no
  administration or account / GDPR route depends on a feature.
* **`GET /v1/me/features`** (approved): features the user can use, with a `beta` badge.
* **`/v1/admin/features`**: list (states and overrides), `PUT /{key}` (state),
  `PUT` / `DELETE /{key}/overrides/{user_id}`. Errors: `404 feature_not_found`,
  `404 account_not_found`, `409 feature_locked`. Every change is journaled in the same
  transaction (`feature.update`, `feature.override.set`, `feature.override.delete`).
* Tests: `tests/test_features.py` (rule, dependency, guard, routes, in-memory fakes) and
  `tests/test_features_integration.py` (seed, constraints, journal, overrides, cascade).

### Added — Beta survey (#28)

* **Migration `A006__beta_survey.sql`**: table `beta_survey_responses` (one row per user:
  `survey_version`, `answers` JSON object, `submitted_at`, `updated_at`), deleted with the
  account by `ON DELETE CASCADE`, and the `survey_version` setting (`2026-12`).
* **Versioned questions** (`app/services/beta_survey.py`): one Pydantic model per survey
  version (`2026-12`: source, sports, weekly hours, practice, sensors, HRV tracking,
  goals — no health question). Every question is optional; answers are stable codes;
  unknown questions or choices and broken rules (two goals at most, `none` alone,
  free texts only with `other`…) are refused.
* **`GET` / `PUT` / `DELETE /v1/me/beta-survey`** (pending, approved): version in force and
  answers, create or replace (`submitted_at` kept), delete (idempotent). Errors: `422`
  (answers, standard validation format, input not echoed), `422 survey_version_mismatch`,
  `503 survey_unavailable`. Not gated by a feature (part of the sign-up). Collected after
  the e-mail verification, at the first login (the account is `pending`).
* **`GET /v1/admin/accounts/{user_id}`**: new field `beta_survey` (answers, or `null`);
  not in the account list. `GET /v1/me` never returns the answers.
* Tests: `tests/test_beta_survey.py` (rules, routes) and
  `tests/test_beta_survey_integration.py` (setting, replace, one row, check constraint,
  cascade); admin detail and `/v1/me` tests.

### Added — E-mails sent by the API (#26)

* **`app/services/mailer.py`**: SMTP sending with `smtplib`, one connection per e-mail,
  certificates verified. `SMTP_SECURITY`: `ssl` (465), `starttls` (587) or `none` (local
  Mailpit only: a password over an unencrypted connection is refused). Text and HTML parts,
  `Reply-To`, `Auto-Submitted: auto-generated`, one e-mail per recipient. The password is
  never logged nor printed.
* **`app/services/mail_templates.py`**: French e-mails from the mock-ups (prompt 16 ter):
  account opened, request not accepted, new request (administrator), registration reopened
  (waiting list, used by #24). Display names escaped in HTML; subject kept on one line.
* **`app/services/notifications.py`**, sent after the response (`BackgroundTasks`):
  approve and reject (single and bulk) tell the user; a new `pending` account at its first
  call tells `MAIL_ADMIN_TO`. The user's address is read from Keycloak when sending, never
  stored. A failure is logged (kind and error type only) and never cancels the action.
* **Configuration**: `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`,
  `SMTP_PASSWORD`, `SMTP_SENDER`, `SMTP_SENDER_NAME`, `MAIL_REPLY_TO`, `MAIL_ADMIN_TO`,
  `APP_URL`. No SMTP host → no e-mail.
* **`IdentityUser.email`**: read from Keycloak for sending only.
* Tests: `tests/test_mailer.py` (connection modes, refusals, headers, templates,
  notifications, routes, first call); every test uses an in-memory fake mailer
  (`tests/conftest.py`), so no test can send a real e-mail.

### Added — Registration periods, cap and `/v1/public/registration` (#25)

* **Migration `A007`**: `registration` setting in `app_settings` (`open`, `closes_at`,
  `max_accounts`, `approval_mode`), **closed by default** with manual approval. Existing
  accounts are not affected.
* **`app/services/registration.py`**: the rule (`refusal`): closed when the switch is off or
  the closing date past; full when the accounts holding a place (every status but
  `rejected`) reach the cap. A missing or unreadable value means closed.
* **First call**: no account while registration is closed (checked before asking Keycloak)
  or full → **`403 registration_closed` / `403 registration_full`**; the Keycloak identity
  is kept, and the user's next call after a reopening creates the account. The cap is
  checked in the same transaction as the creation, under an advisory lock: concurrent first
  calls never exceed it. Automatic approval creates the account `approved` and sends
  « compte ouvert » to the user and « Nouveau compte bêta ouvert » to `MAIL_ADMIN_TO`.
* **`GET /v1/public/registration`** (no token): `open`, `reason` (`closed` / `full`),
  `closes_at` while open; the number of places is never given.
* **`GET` / `PUT /v1/admin/settings/registration`**: whole setting (every field required),
  places taken and effective state; each change journaled (`registration.update`, previous
  and new value).
* **Rate limit on `/v1/public/*`**: in-memory sliding window per client address,
  `PUBLIC_RATE_LIMIT_PER_MINUTE` (default 30) → `429 rate_limited` with `Retry-After`.
* Keycloak's own registration switch is not changed by the API (its service account keeps
  `manage-users` only): it is opened and closed by hand, alongside.
* Tests: `tests/test_registration.py` (rule, public route, settings, rate limit),
  `tests/test_first_login.py` (barrier, approval modes), `tests/test_mailer.py`,
  `tests/test_registration_integration.py` (setting and journal, cap, eight concurrent first
  calls for three places). Unit tests start with registration open (`tests/conftest.py`).

### Added — Waiting list `/v1/public/waitlist` (#24)

* **Migration `A008`**: `waitlist` table (`email` primary key, stored in lower case,
  `consent_at`, `notified_at` = sending in progress). No link to an account.
* **`POST /v1/public/waitlist`** (no token, public rate limit): `{"email", "consent": true}`
  while registration is closed or full → **`202 {"status": "accepted"}`, the same answer
  for a new or an already listed address** (no enumeration; asking again renews the
  consent). Registration open → `409 registration_open`. `consent` missing or not `true`,
  or an invalid address → `422`. List full (`WAITLIST_MAX_ENTRIES`, default 10000) → same
  answer, address not added (logged without it).
* **`GET /v1/admin/waitlist`**: count, retention and export of the addresses.
  **`DELETE /v1/admin/waitlist/{email}`**: deletion on request (`waitlist.delete`).
* **`POST /v1/admin/waitlist/notify`**: only while registration is open (otherwise
  `409 registration_closed` / `registration_full`), and with SMTP configured (otherwise
  `503 mailer_unavailable`). The addresses are claimed in one transaction and journaled as a
  count (`waitlist.notify`); after the response, « Les inscriptions à la bêta cardioanalysis
  sont ouvertes » is sent to each, and each address is **deleted once its e-mail has left**.
  Failed addresses stay for the next notify; a claim interrupted by a crash is retried
  after an hour.
* **Retention**: an address never notified is deleted after `WAITLIST_RETENTION_DAYS`
  (default 365), purged whenever the list is read or written. No address in the logs or
  the journal.
* Tests: `tests/test_waitlist.py` (address check, same answer, consent, rate limit,
  administration, notify and failures, logs without addresses),
  `tests/test_waitlist_integration.py` (renewal, CHECK, cap, retention, claims, deletion
  after sending with the mailer mocked).

### Changed — Dependencies

* **cardiolab ≥ 0.6.0** (was 0.3.0): erasure of a user's data, used by the account deletion.
* `filelock` 4.3.3 (development, through `pre-commit`): fixes known vulnerabilities.

### Changed — Documentation

* **README** reorganised: overview, architecture, authentication and authorization, local
  setup, configuration, API reference (with features), migrations, tests, CI/CD. The Docker
  example maps port `8001` (Keycloak uses `8080` locally).

### Changed — Tests

* **`tests/tokens.py`**: throwaway RSA key pair, fake JWKS client and Keycloak-shaped token
  factory; installed for every test by `tests/conftest.py`, so unit tests never need Keycloak.
* New unit tests: token signed by another key, unknown key id, HS256 token keyed with the
  public key, unsigned token (`alg: none`), wrong issuer or audience, missing required
  claims, ID/refresh token types, JWKS unreachable (503), issuer not configured (503).
* **`tests/test_keycloak_integration.py`** (marker `keycloak`, deselected by default,
  `pytest -m keycloak`): real access, ID and refresh tokens of a throwaway Keycloak user;
  with the real admin API, first call (pending account), `DELETE /v1/me` (user gone from
  Keycloak, login refused, old token gets `account_missing`) and suspension (refresh token
  refused).
* K3 unit tests: `tests/test_keycloak_admin.py` (requests, token cache, errors, secret never
  logged), `tests/test_first_login.py`, session revocation in `tests/test_admin_api.py`,
  first call and race between two connections in `tests/test_accounts_integration.py`.
* **`tests/conftest.py`**: starts the Postgres of the local `identity/` stack (instead of
  Supabase's `db` + `supavisor`), and Keycloak too for `-m keycloak`; stops only what it
  started. `IDENTITY_DIR` / `IDENTITY_ENV_FILE` replace `SUPABASE_DIR` / `SUPABASE_ENV_FILE`.

### Removed — Supabase stack (K5)

* **`example/auth/`**: the self-hosted Supabase stack added in 0.2.0 is removed, now that
  data and accounts run on PostgreSQL + Keycloak in every environment.

## [0.2.0] - 2026-11-03

Content of milestone **V-0.2.0**: authentication with a self-hosted Supabase.

### Added — Authentication (Supabase Auth)

* **`app/auth/`**: FastAPI dependency `get_current_user()` verifying the access tokens issued
  by Supabase Auth. Verification is purely cryptographic (HS256 signature checked against
  `SUPABASE_JWT_SECRET`, audience `authenticated`): no network call to Supabase on each
  request. The static `anon` / `service_role` API keys carry no audience and are rejected.
  Missing or malformed `Authorization` header, invalid or expired token → **401**.
* **`GET /me`** (protected): the authenticated user (`id`, `email`, `role`) plus their HRV
  profile read from cardiolab's `user_profiles` table (`primary_protocol`, `sex`,
  `birth_year`, `height_cm`, `hr_max`, `hr_rest`, `weight_kg`). A missing profile is not an
  error (`profile: null`); database unreachable → **503**.
* **`app/services/db.py`**: `get_repository()`, the single place where cardiolab's
  `HRVRepository` is imported (PostgreSQL access).
* **Configuration**: `SUPABASE_URL`, `SUPABASE_JWT_SECRET` and `DB_HOST` / `DB_PORT` /
  `DB_NAME` / `DB_USER` / `DB_PASSWORD`. `ENV_FILE` loads another env file instead of `.env`
  (e.g. `ENV_FILE=.env.nas` to point at another backend).

### Added — Self-hosted Supabase stack (`example/auth/`)

* Generic, secret-free Docker Compose stack based on the official Supabase self-hosting
  setup, with its guide in French (`example/auth/README.md`): key generation, start modes
  (full, minimal without Studio, pgAdmin), user creation, connecting this API, running the
  stack only for tests or permanently, server security.
* The guide shows how to create an application role limited to its own schema (not a
  superuser). With Supavisor (the pooler exposed on the host), the database user is
  `<role>.<POOLER_TENANT_ID>`.

### Added — Tests

* Unit tests of the JWT dependency and of `/me` (repository mocked, tokens signed with a
  test secret).
* Integration tests (marker `integration`) against a real PostgreSQL, in an isolated table
  created and dropped by each test; skipped when `DB_HOST_TEST` is not set.
* Locally, `tests/conftest.py` starts the minimal Supabase stack (`db`, `supavisor`) when
  integration tests are collected, and stops it at the end if it started it. Its location is
  set by `SUPABASE_DIR` / `SUPABASE_ENV_FILE` (defaults: `../cardioanalysis-supabase-local-nas`
  and `local/.env`; `local/auth` and `.env` for a stack copied from `example/auth`).
* 12 tests, 95 % coverage of `app/` (minimum 80 %).

### Added — Docker image

* Multi-stage `Dockerfile` (`python:3.13-slim`), non-root user, `HEALTHCHECK` on `/health`,
  bytecode compiled at build time (`UV_COMPILE_BYTECODE=1`: faster container start).
  `.dockerignore` keeps every `.env` file out of the image.
* Built, scanned and published to the project's GitLab registry by the CI on `V-x.y.z` tags.

### Changed — Python 3.13 and uv

* **Python 3.13 minimum** (`requires-python = ">=3.13"`, `.python-version`).
* **uv** manages the dependencies: `uv.lock` committed, development tools in the `dev`
  dependency group, installed with `uv sync`. The CI installs with `uv sync --frozen` and
  fails if `uv.lock` is out of date.

### Changed — CI

* Centralised pipeline included as the **component `python-fastapi@1.0.0`** (instead of
  `include: project`). Every input is written explicitly, defaults included, so the active
  checks can be read in `.gitlab-ci.yml`: version check, Ruff lint and format, SAST,
  dependency scan, Dockerfile check and image scan are all blocking.
* Integration tests run in the CI against a disposable `postgres` service.

### Fixed

* `app/config.py` now loads `.env` from the project root instead of the current working
  directory (it was never loaded when the app was started from another folder).

## [0.1.0] - 2026-07-17

### Added

* Project scaffold: `app/` package (`routers`, `schemas`, `services`), configuration from
  environment variables, application version read from `pyproject.toml`.
* `GET /health`: service health check, with its Pydantic response model and unit test.
* Ruff and pre-commit.
* GitLab CI using the centralised pipeline `pipeline-python-centralisee`.
