"""FastAPI application factory.

Creates the FastAPI instance, registers all routers, and manages
the application lifespan (database connection open and close).
"""

import logging
import time

from fastapi import FastAPI, Request

from app import access_log, validation
from app.config import APP_VERSION, CORS_ALLOWED_ORIGINS
from app.cors import allow_origins, parse_origins
from app.routers import (
    admin_features_router,
    admin_registration_router,
    admin_router,
    admin_waitlist_router,
    auth_router,
    beta_survey_router,
    consents_router,
    features_router,
    health_router,
    imports_router,
    measurements_router,
    profile_router,
    public_registration_router,
    public_waitlist_router,
)

# ── Routers ───────────────────────────────────────────────────────────────────
# from app.routers import parse_router, analyze_router, sessions_router, analytics_router

logger = logging.getLogger(__name__)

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

app = FastAPI(
    title="cardioanalysis-api",
    summary="HRV analysis REST API for cardiac monitoring and athlete performance tracking.",
    description=description,
    version=APP_VERSION,
    contact={
        "name": "Julien MILON",
        "email": "julienmilon.devsecops@gmail.com",
        # "url": ""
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


@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    """Measure and attach request processing time to the response headers."""
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    logger.debug("Request processed in %.4f seconds", process_time)
    response.headers["X-Process-Time"] = str(process_time)
    return response


# Server logs: time, method, route and status; no address, id or date
access_log.install(app.routes)

# Last: CORS must wrap the middlewares above (see allow_origins).
allow_origins(app, parse_origins(CORS_ALLOWED_ORIGINS))
