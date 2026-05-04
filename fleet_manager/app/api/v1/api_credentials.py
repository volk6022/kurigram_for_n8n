from fastapi import APIRouter, HTTPException, status

from app.api import deps


router = APIRouter(prefix="/v1/api-credentials", tags=["api_credentials"])


@router.post("/")
async def create_api_credential(
    db: deps.GetDB, api_key: deps.VerifyAPIKey, request: dict
):
    from app.db.models import ApiCredential

    new_cred = ApiCredential(
        api_id=request["api_id"], api_hash=request["api_hash"], account_count=0
    )
    db.add(new_cred)
    await db.commit()
    await db.refresh(new_cred)

    return {
        "id": new_cred.id,
        "api_id": new_cred.api_id,
        "account_count": new_cred.account_count,
    }


@router.get("/{credential_id}")
async def get_api_credential(
    credential_id: int, db: deps.GetDB, api_key: deps.VerifyAPIKey
):
    from sqlalchemy import select
    from app.db.models import ApiCredential

    stmt = select(ApiCredential).where(ApiCredential.id == credential_id)
    result = await db.execute(stmt)
    cred = result.scalar_one_or_none()

    if not cred:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Credential not found"
        )

    return {"id": cred.id, "api_id": cred.api_id, "account_count": cred.account_count}
