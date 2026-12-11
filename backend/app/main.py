import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.app.api.auth import router as auth_router, admin_router
from backend.app.api.admin import router as admin_users_router
from backend.app.api.dashboard import router as dashboard_router
from backend.app.api.messaging import router as messaging_router, v2_router as messaging_v2_router
from backend.app.api.files import router as files_router
from backend.app.api.projects import router as projects_router
from backend.app.api.developer import router as developer_router
from backend.app.api.developer_center import router as developer_center_router
from backend.app.api.social import router as social_router
from backend.app.notifications.api import router as notifications_router
from backend.app.api.security import router as security_router
from backend.app.api.workspaces import gateway_router as workspace_gateway_router, router as workspaces_router
from backend.app.api.messaging_extra import router as messaging_extra_router
from backend.app.api.parent import router as parent_router
from backend.app.api.health import router as health_router
from backend.app.api.meta import router as meta_router
from backend.app.core.config import get_settings
from backend.app.core.http_security import security_middleware
from backend.app.core.logging import configure_logging
from backend.app.db import init_db

settings = get_settings()
configure_logging(settings)
logger = logging.getLogger("crafthub.system")

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    logger.info("Backend starting", extra={"component": "SYSTEM", "event": "startup"})
    yield
    logger.info("Backend stopping", extra={"component": "SYSTEM", "event": "shutdown"})

app = FastAPI(title=settings.app_name, version="0.1.3", lifespan=lifespan)
app.middleware("http")(security_middleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"], allow_headers=["*"])
app.include_router(health_router)
app.include_router(meta_router)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(admin_users_router)
app.include_router(dashboard_router)
app.include_router(messaging_router)
app.include_router(messaging_v2_router)
app.include_router(files_router)
app.include_router(projects_router)
app.include_router(developer_router)
app.include_router(developer_center_router)
app.include_router(social_router)
app.include_router(notifications_router)
app.include_router(security_router)
app.include_router(workspaces_router)
app.include_router(workspace_gateway_router)
app.include_router(messaging_extra_router)
app.include_router(parent_router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=False)
