from fastapi import APIRouter
from backend.app.core.config import get_settings

router = APIRouter(prefix="/health", tags=["health"])

@router.get("")
async def health() -> dict[str, str]:
    return {"status": "ok"}

@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}

@router.get("/ready")
async def ready() -> dict[str, str]:
    return {"status": "ok", "environment": get_settings().environment}
