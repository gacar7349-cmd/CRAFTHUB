"""Application composition for the CraftHub API.

The entrypoint stays intentionally thin. New infrastructure, middleware and
routers should be wired here so the runtime composition remains in one place.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.admin import router as admin_users_router
from backend.app.api.auth import admin_router, router as auth_router
from backend.app.api.dashboard import router as dashboard_router
from backend.app.api.developer import router as developer_router
from backend.app.api.developer_center import router as developer_center_router
from backend.app.api.files import router as files_router
from backend.app.api.health import router as health_router
from backend.app.api.messaging import manager as messaging_manager, router as messaging_router, v2_router as messaging_v2_router
from backend.app.api.messaging_extra import router as messaging_extra_router
from backend.app.api.meta import router as meta_router
from backend.app.api.parent import router as parent_router
from backend.app.api.projects import router as projects_router
from backend.app.api.security import router as security_router
from backend.app.api.social import router as social_router
from backend.app.api.workspaces import gateway_router as workspace_gateway_router, router as workspaces_router
from backend.app.core.config import get_settings
from backend.app.core.http_security import security_middleware
from backend.app.core.logging import configure_logging
from backend.app.core.version import APP_VERSION
from backend.app.core.database import init_db
from backend.app.notifications.api import router as notifications_router


logger = logging.getLogger("crafthub.system")


def _routers() -> tuple:
    """Return all HTTP routers in the order used by the public API."""

    return (
        health_router,
        meta_router,
        auth_router,
        admin_router,
        admin_users_router,
        dashboard_router,
        messaging_router,
        messaging_v2_router,
        files_router,
        projects_router,
        developer_router,
        developer_center_router,
        social_router,
        notifications_router,
        security_router,
        workspaces_router,
        workspace_gateway_router,
        messaging_extra_router,
        parent_router,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    logger.info("Backend starting", extra={"component": "SYSTEM", "event": "startup"})
    yield
    await messaging_manager.shutdown()
    logger.info("Backend stopping", extra={"component": "SYSTEM", "event": "shutdown"})


def create_app() -> FastAPI:
    """Build a configured CraftHub application instance."""

    settings = get_settings()
    configure_logging(settings)
    app = FastAPI(title=settings.app_name, version=APP_VERSION, lifespan=lifespan)
    app.middleware("http")(security_middleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )
    for router in _routers():
        app.include_router(router)
    return app
