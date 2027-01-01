"""FastAPI application factory.

Creates the FastAPI instance and registers all routers. At startup, the
Keycloak issuer is checked (https, except on the local machine).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import access_log, http_guard, validation
from app.auth.issuer import check_issuer
from app.config import (
    ALLOWED_HOSTS,
    API_DOCS_ENABLED,
    APP_VERSION,
    CORS_ALLOWED_ORIGINS,
    KEYCLOAK_ALLOW_INSECURE_HTTP,
    KEYCLOAK_ISSUER,
)
from app.cors import allow_origins, parse_origins
from app.routers import (
    admin_features_router,
    admin_registration_router,
    admin_router,
    admin_waitlist_router,
    auth_router,
    beta_survey_router,
    calendar_router,
    consents_router,
    features_router,
    fitness_router,
    health_router,
    imports_router,
    measurements_router,
    profile_router,
    public_registration_router,
    public_waitlist_router,
    reference_router,
    training_load_router,
    workouts_router,
)

# ── Routers ───────────────────────────────────────────────────────────────────
# from app.routers import parse_router, analyze_router, sessions_router, analytics_router

description = """
REST API exposing the **cardiolab** HRV analysis toolkit as an HTTP service.

Designed for cardiac rhythm monitoring and performance tracking — from resting HRV
to advanced physiological protocols and training load management.

## Protocols
- **Resting HRV** — time-domain, frequency-domain and non-linear features (RMSSD, LF/HF, DFA α1, SampEn…)
- **Orthostatic** — supine vs. standing autonomic response, readiness and autonomic scores
- **Cardiac coherence** — coherence score, resonance frequency analysis
- **Heart Rate Recovery (HRR)** — post-exercise recovery kinetics
- **Cardiac drift** — HRV stability during prolonged effort
- **VO2max** — aerobic capacity estimation from HRV

## Analytics
- **Readiness scoring** — baseline-relative score (0–100) integrating multiple HRV metrics
- **Training load** — ATL, CTL, TSB and TRIMP modelling (Banister & HRV-based)

## Data import
Polar (.txt/.csv/.rr), HRV4Training (.csv), Apple Health (.xml), Garmin (.fit/.csv)

## Scientific foundation
All computations are performed by [cardiolab](https://gitlab.com/project-jmilon-devsecops/cardioanalysis/core/cardiolab),
the scientific core of the cardioanalysis platform.
References: Task Force 1996, Shaffer & Ginsberg 2017.
"""


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Refuse to start with a plain-http Keycloak issuer (app/auth/issuer.py)."""
    check_issuer(KEYCLOAK_ISSUER, allow_insecure_http=KEYCLOAK_ALLOW_INSECURE_HTTP)
    yield


app = FastAPI(
    lifespan=lifespan,
    # /docs, /redoc and /openapi.json only when asked for (API_DOCS_ENABLED);
    # app.openapi() keeps working for the generation of the front's types
    docs_url="/docs" if API_DOCS_ENABLED else None,
    redoc_url="/redoc" if API_DOCS_ENABLED else None,
    openapi_url="/openapi.json" if API_DOCS_ENABLED else None,
    title="cardioanalysis-api",
    summary="HRV analysis REST API for cardiac monitoring and athlete performance tracking.",
    description=description,
    version=APP_VERSION,
    contact={
        "name": "cardioanalysis",
        "email": "contact@cardioanalysis.fr",
    },
    license_info={
        "name": "AGPL-3.0",
        "url": "https://www.gnu.org/licenses/agpl-3.0.en.html",
    },
)

# /health stays at the root (Docker healthcheck, monitoring); business routes are
# versioned under /v1 so that a future /v2 can coexist with them.
API_V1_PREFIX = "/v1"

app.include_router(health_router)
app.include_router(auth_router, prefix=API_V1_PREFIX)
app.include_router(profile_router, prefix=API_V1_PREFIX)
app.include_router(imports_router, prefix=API_V1_PREFIX)
app.include_router(measurements_router, prefix=API_V1_PREFIX)
app.include_router(fitness_router, prefix=API_V1_PREFIX)
app.include_router(workouts_router, prefix=API_V1_PREFIX)
app.include_router(training_load_router, prefix=API_V1_PREFIX)
app.include_router(calendar_router, prefix=API_V1_PREFIX)
app.include_router(reference_router, prefix=API_V1_PREFIX)
app.include_router(consents_router, prefix=API_V1_PREFIX)
app.include_router(beta_survey_router, prefix=API_V1_PREFIX)
app.include_router(features_router, prefix=API_V1_PREFIX)
app.include_router(admin_router, prefix=API_V1_PREFIX)
app.include_router(admin_features_router, prefix=API_V1_PREFIX)
app.include_router(admin_registration_router, prefix=API_V1_PREFIX)
app.include_router(public_registration_router, prefix=API_V1_PREFIX)
app.include_router(admin_waitlist_router, prefix=API_V1_PREFIX)
app.include_router(public_waitlist_router, prefix=API_V1_PREFIX)

# 422 without the values received (they may be health data)
validation.install(app)

# 413 over 64 KB outside the imports; 400 for an unknown host name (none
# checked when ALLOWED_HOSTS is empty); no-store, nosniff, no-referrer everywhere
http_guard.install(app, http_guard.parse_hosts(ALLOWED_HOSTS))


# Server logs: time, method, route and status; no address, id or date
access_log.install(app.routes)

# Last: CORS must wrap the middlewares above (see allow_origins).
allow_origins(app, parse_origins(CORS_ALLOWED_ORIGINS))
