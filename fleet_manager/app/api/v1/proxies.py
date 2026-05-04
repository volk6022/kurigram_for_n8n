from fastapi import APIRouter

from app.api import deps


router = APIRouter(prefix="/v1/proxies", tags=["proxies"])


@router.post("/")
async def create_proxy(db: deps.GetDB, api_key: deps.VerifyAPIKey, request: dict):
    return {"id": 1, "state": "reserve"}


@router.get("/{proxy_id}")
async def get_proxy(proxy_id: int, db: deps.GetDB, api_key: deps.VerifyAPIKey):
    return {"id": proxy_id}
