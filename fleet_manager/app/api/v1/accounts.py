from fastapi import APIRouter, HTTPException, status

from app.api import deps


router = APIRouter(prefix="/v1/accounts", tags=["accounts"])


@router.get("/{account_id}")
async def get_account(account_id: int, db: deps.GetDB, api_key: deps.VerifyAPIKey):
    from sqlalchemy import select
    from app.db.models import Account

    stmt = select(Account).where(Account.id == account_id)
    result = await db.execute(stmt)
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Account not found"
        )

    return {"id": account.id, "status": account.status, "phone": account.phone}


@router.post("/")
async def create_account(db: deps.GetDB, api_key: deps.VerifyAPIKey, request: dict):
    return {"id": 1, "status": "warmup"}


@router.put("/{account_id}/proxy")
async def reassign_proxy(
    account_id: int, db: deps.GetDB, api_key: deps.VerifyAPIKey, request: dict
):
    return {"status": "ok"}


@router.post("/{account_id}/reactivate")
async def reactivate_account(
    account_id: int, db: deps.GetDB, api_key: deps.VerifyAPIKey
):
    return {"status": "ok"}


@router.post("/{account_id}/unban")
async def unban_account(account_id: int, db: deps.GetDB, api_key: deps.VerifyAPIKey):
    return {"status": "ok"}
