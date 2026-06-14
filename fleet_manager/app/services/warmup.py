from datetime import datetime, timedelta
from typing import Optional

from app.core.constants import WarmupTier
from app.core import safety_config
# Re-exported so the FR-110 / data-model §9 test can assert on the canonical
# defaults; the LIVE values are read through safety_config (hot-reloadable, FR-145).
from app.core.safety_defaults import TIER_ORDER, WARMUP_SCHEDULES  # noqa: F401


def _tiers(use_case: str) -> dict:
    """Tiers for a use-case from the HOT-reloadable safety config (FR-145)."""
    sched = safety_config.get_warmup_schedules().get(use_case)
    return sched["tiers"] if sched else {}


def _cumulative_days(use_case: str, through_tier: str) -> int:
    """Warmup-days required to COMPLETE `through_tier` (sum of every tier's `days`
    from fresh up to and including it)."""
    tiers = _tiers(use_case)
    total = 0
    for t in TIER_ORDER:
        cfg = tiers.get(t)
        if cfg:
            total += cfg["days"]
        if t == through_tier:
            break
    return total


class WarmupPipeline:
    def get_allowed_actions(self, account) -> list[str]:
        cfg = _tiers(account.use_case).get(account.warmup_tier)
        return list(cfg["actions"]) if cfg else []

    async def advance_tier_if_due(self, account, db, webhook_sender) -> Optional[str]:
        if account.warmup_day < 0 or account.warmup_tier == WarmupTier.READY:
            return None

        use_case = account.use_case
        if use_case not in WARMUP_SCHEDULES:
            return None

        current_tier = account.warmup_tier
        if current_tier not in TIER_ORDER:
            return None

        current_idx = TIER_ORDER.index(current_tier)
        if current_idx + 1 >= len(TIER_ORDER):
            return None

        # Advance only after the account has spent the full cumulative day budget
        # for the current tier (per-tier `days` summed fresh..current) — FR-110.
        if account.warmup_day < _cumulative_days(use_case, current_tier):
            return None

        new_tier = TIER_ORDER[current_idx + 1]

        if new_tier != account.warmup_tier:
            from app.core.constants import AccountStatus
            from app.core.config import get_settings
            from app.services.webhook_sender import WebhookSender

            old_tier = account.warmup_tier
            account.warmup_tier = new_tier

            if new_tier == WarmupTier.READY:
                account.status = AccountStatus.ACTIVE

            await db.commit()

            settings = get_settings()
            webhook = WebhookSender()

            event = {
                "event": "warmup_transition"
                if new_tier != WarmupTier.READY
                else "warmup_complete",
                "account_id": account.id,
                "from_tier": old_tier,
                "to_tier": new_tier,
            }

            await webhook.send(
                delivery_id=0, url=settings.N8N_SYSTEM_WEBHOOK_URL, payload=event
            )

            return new_tier

        return None

    async def select_cross_pair(
        self, source_account_id: int, db, target_pool: list[int]
    ) -> Optional[int]:
        from sqlalchemy import select
        from app.db.models import WarmupCrossPair

        since = datetime.utcnow() - timedelta(days=7)

        stmt = select(WarmupCrossPair).where(
            WarmupCrossPair.source_account_id == source_account_id,
            WarmupCrossPair.created_at >= since,
        )
        result = await db.execute(stmt)
        pairs = result.scalars().all()

        used_targets = {p.target_account_id for p in pairs}

        recent_targets = set()
        for pair in pairs:
            if pair.target_account_id in target_pool:
                recent_targets.add(pair.target_account_id)

        available = [
            t for t in target_pool if t not in used_targets and t != source_account_id
        ]

        if not available:
            return None

        for candidate in available:
            if await self._would_form_ring(source_account_id, candidate, db):
                continue
            return candidate

        return None

    async def _would_form_ring(self, source: int, target: int, db) -> bool:
        from sqlalchemy import select
        from app.db.models import WarmupCrossPair
        from collections import deque

        visited: set[int] = set()
        queue: deque[int] = deque([target])

        while queue:
            current = queue.popleft()
            if current == source:
                return True
            if current in visited:
                continue
            visited.add(current)

            stmt = select(WarmupCrossPair.target_account_id).where(
                WarmupCrossPair.source_account_id == current
            )
            result = await db.execute(stmt)
            for (neighbor,) in result.all():
                if neighbor not in visited:
                    queue.append(neighbor)

        return False

    async def schedule_cross_message(self, source_id: int, target_id: int, db) -> None:
        from app.db.models import WarmupCrossPair

        cooldown = datetime.utcnow() + timedelta(days=2)

        pair = WarmupCrossPair(
            source_account_id=source_id,
            target_account_id=target_id,
            action_type="cross_message_reply",
            cooldown_until=cooldown,
        )
        db.add(pair)
        await db.commit()

        from app.db.models import Task

        task = Task(
            external_id=f"warmup-{source_id}-{target_id}",
            account_id=source_id,
            task_type="warmup_action",
            payload={"action": "cross_message_reply", "target_id": target_id},
            status="queued",
        )
        db.add(task)
        await db.commit()
