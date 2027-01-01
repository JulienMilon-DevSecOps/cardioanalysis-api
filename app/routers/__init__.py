"""HTTP routers for the cardioanalysis API."""

from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.beta_survey import router as beta_survey_router
from app.routers.calendar import router as calendar_router
from app.routers.consents import router as consents_router
from app.routers.features import admin_router as admin_features_router
from app.routers.features import router as features_router
from app.routers.fitness import router as fitness_router
from app.routers.health import router as health_router
from app.routers.imports import router as imports_router
from app.routers.measurements import router as measurements_router
from app.routers.profile import router as profile_router
from app.routers.reference import router as reference_router
from app.routers.registration import admin_router as admin_registration_router
from app.routers.registration import public_router as public_registration_router
from app.routers.training_load import router as training_load_router
from app.routers.waitlist import admin_router as admin_waitlist_router
from app.routers.waitlist import public_router as public_waitlist_router
from app.routers.workouts import router as workouts_router

__all__ = [
    "admin_features_router",
    "admin_registration_router",
    "admin_router",
    "admin_waitlist_router",
    "auth_router",
    "beta_survey_router",
    "consents_router",
    "features_router",
    "calendar_router",
    "fitness_router",
    "health_router",
    "imports_router",
    "measurements_router",
    "profile_router",
    "public_registration_router",
    "public_waitlist_router",
    "reference_router",
    "training_load_router",
    "workouts_router",
]
