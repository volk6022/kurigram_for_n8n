from pyrogram import Client


class StatelessManager:
    async def execute(self, account_id: int, action_fn, db):
        from sqlalchemy import select
        from app.db.models import Account, ApiCredential, Proxy

        stmt = select(Account).where(Account.id == account_id)
        result = await db.execute(stmt)
        account = result.scalar_one_or_none()

        if not account:
            raise ValueError(f"Account {account_id} not found")

        stmt = select(ApiCredential).where(
            ApiCredential.id == account.api_credential_id
        )
        result = await db.execute(stmt)
        credential = result.scalar_one_or_none()

        stmt = select(Proxy).where(Proxy.id == account.proxy_id)
        result = await db.execute(stmt)
        proxy = result.scalar_one_or_none()

        async with Client(
            session_string=account.session_string,
            api_id=credential.api_id,
            api_hash=credential.api_hash,
            proxy=proxy.url if proxy else None,
            device_model=account.device_model,
            system_version=account.system_version,
            app_version=account.app_version,
            lang_code=account.lang_code,
            system_lang_code=account.system_lang_code,
        ) as client:
            result = await action_fn(client)
            return result
