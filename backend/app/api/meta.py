from fastapi import APIRouter

router = APIRouter(prefix="/api/v1", tags=["meta"])

@router.get("/meta")
async def meta() -> dict[str, str]:
    return {"name": "CraftHub API", "version": "0.1.0", "status": "foundation"}
