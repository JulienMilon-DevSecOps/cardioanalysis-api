"""HTTP routers for the cardioanalysis API."""

from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.consents import router as consents_router
from app.routers.health import router as health_router

__all__ = ["admin_router", "auth_router", "consents_router", "health_router"]
