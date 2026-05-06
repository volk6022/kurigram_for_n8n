import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.constants import AccountStatus, TaskStatus
from app.core.config import get_settings
from app.db.models import Account, Task
from app.services import geo_match, working_hours
from app.services.geo_match import RiskLevel
from app.services.webhook_sender import WebhookSender


logger = logging.getLogger(__name__)


class BaseTask:
    @staticmethod
    async def prepare(ctx, account_id: int, db) -> Optional[dict]:
        stmt = select(Account).options(selectinload(Account.proxy)).where(Account.id == account_id)
        result = await db.execute(stmt)
        account = result.scalar_one_or_none()

        if not account:
            return None

        if account.status == AccountStatus.BANNED:
            logger.warning(f"account_{account_id}_banned skipping")
            return None

        geo_result = geo_match.GeoMatchValidator().validate(
            phone_country=account.phone_country,
            proxy_country=account.proxy.country if account.proxy else "XX",
        )

        if geo_result.risk == RiskLevel.CRITICAL:
            account.status = AccountStatus.SLEEPING
            await db.commit()
            await WebhookSender().send(
                delivery_id=0,
                url=get_settings().N8N_SYSTEM_WEBHOOK_URL,
                payload={"event": "geo_reject", "account_id": account_id},
            )
            return None

        if account.flood_until and account.flood_until > datetime.now(timezone.utc):
            logger.info(f"account_{account_id}_flood_until_{account.flood_until}")
            return None

        guard = working_hours.WorkingHoursGuard()
        allowed, deferred_until = guard.check(account, datetime.utcnow())

        if not allowed and deferred_until:
            stmt = (
                select(Task)
                .where(Task.account_id == account_id, Task.status == TaskStatus.QUEUED)
                .order_by(Task.priority.desc())
                .limit(1)
            )
            result = await db.execute(stmt)
            queued_task = result.scalar_one_or_none()

            if queued_task:
                queued_task.status = TaskStatus.DEFERRED
                queued_task.deferred_until = deferred_until
                await db.commit()

            logger.info(
                f"account_{account_id}_outside_work_hours deferring to {deferred_until}"
            )

        stmt = select(Task).where(
            Task.account_id == account_id, Task.status == TaskStatus.EXECUTING
        )
        result = await db.execute(stmt)
        executing_task = result.scalar_one_or_none()

        if executing_task:
            logger.info(f"account_{account_id}_has_executing_task skipping")
            return None

        return {"account": account}

    @staticmethod
    async def enqueue_next(account_id: int, db) -> None:
        from arq import create_pool

        stmt = (
            select(Task)
            .where(Task.account_id == account_id, Task.status == TaskStatus.QUEUED)
            .order_by(Task.priority.desc(), Task.created_at)
            .limit(1)
        )
        result = await db.execute(stmt)
        next_task = result.scalar_one_or_none()

        if next_task:
            import settings

            pool = await create_pool(settings.REDIS_URL)
            await pool.enqueue_job(next_task.task_type, task_id=next_task.id)
