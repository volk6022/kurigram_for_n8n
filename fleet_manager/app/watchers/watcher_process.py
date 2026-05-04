import asyncio
import logging
import os
import sys
from pyrogram import Client, filters

from app.db.session import get_engine, get_session_maker
from app.db.redis_client import get_redis
from app.db.models import Base
from app.watchers.rotation_manager import WatcherRotationManager
from app.watchers.update_handler import UpdateHandler
from app.core import logging as app_logging


logger = logging.getLogger(__name__)


async def main():
    app_logging.setup_logging()

    process_id = int(os.environ.get("WATCHER_PROCESS_ID", os.getpid()))
    logger.info(f"watcher_starting process_id={process_id}")

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = get_session_maker()
    redis_conn = await get_redis()

    rotation_mgr = WatcherRotationManager(process_id)

    async with session_maker() as db:
        account_ids = await rotation_mgr.on_startup(db)

    if not account_ids:
        logger.warning("no_active_accounts")
        return

    clients = []

    async with session_maker() as db:
        from sqlalchemy import select
        from app.db.models import Account, ApiCredential, Proxy

        for account_id in account_ids:
            stmt = select(Account).where(Account.id == account_id)
            result = await db.execute(stmt)
            account = result.scalar_one_or_none()

            if not account:
                continue

            stmt = select(ApiCredential).where(
                ApiCredential.id == account.api_credential_id
            )
            result = await db.execute(stmt)
            credential = result.scalar_one_or_none()

            stmt = select(Proxy).where(Proxy.id == account.proxy_id)
            result = await db.execute(stmt)
            proxy = result.scalar_one_or_none()

            try:
                client = Client(
                    session_string=account.session_string,
                    api_id=credential.api_id,
                    api_hash=credential.api_hash,
                    proxy=proxy.url if proxy else None,
                    device_model=account.device_model,
                    system_version=account.system_version,
                    app_version=account.app_version,
                    lang_code=account.lang_code,
                    system_lang_code=account.system_lang_code,
                )

                @client.on(filters.incoming_message)
                async def handle_msg(client, message):
                    await UpdateHandler().handle_new_message(
                        client=client,
                        account_id=account_id,
                        message=message,
                        db=session_maker,
                        redis_conn=redis_conn,
                    )

                clients.append(client)
                logger.info(f"client_created account_id={account_id}")

            except Exception as e:
                logger.error(f"client_creation_failed account={account_id}: {e}")

    logger.info(f"watcher_ready process_id={process_id} clients={len(clients)}")

    async def monitor_memory():
        import psutil

        while True:
            await asyncio.sleep(30)
            mem_percent = psutil.virtual_memory().percent
            if mem_percent > 85:
                logger.warning(f"memory_threshold_exceeded {mem_percent}%")
                sys.exit(1)

    memory_task = asyncio.create_task(monitor_memory())

    async def heartbeat_loop():
        while True:
            await asyncio.sleep(60)
            async with session_maker() as db:
                await rotation_mgr.heartbeat(db)

    heartbeat_task = asyncio.create_task(heartbeat_loop())

    async with clients:
        tasks = [asyncio.create_task(c.start()) for c in clients]
        await asyncio.gather(*tasks)

    memory_task.cancel()
    heartbeat_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
