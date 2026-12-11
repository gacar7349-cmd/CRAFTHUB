from fastapi import APIRouter
from backend.app.core.version import APP_VERSION

router = APIRouter(prefix="/api/v1", tags=["meta"])

@router.get("/meta")
async def meta() -> dict[str, str]:
    return {"name": "CraftHub API", "version": APP_VERSION, "status": "foundation"}
