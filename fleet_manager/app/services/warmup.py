from datetime import datetime, timedelta
from typing import Optional

from app.core.constants import WarmupTier


# Authoritative warmup schedule — data-model.md §9 (FR-110, fixes defect C9).
# Per-tier `days` are DURATIONS in that tier; the per-use-case total equals their
# sum (reactions 7 / join_groups 14 / cold_dm 30 / inviting 45). Tier advancement
# uses the CUMULATIVE day threshold (days summed fresh..current), so a `fresh`
# account emits zero cold messages until it reaches `ready`.
WARMUP_SCHEDULES = {
    "reactions": {
        "total_days": 7,
        "tiers": {
            "fresh":        {"days": 1, "actions": ["profile_setup", "subscribe_channels", "read"]},
            "basic":        {"days": 2, "actions": ["react", "read", "subscribe_channels"]},
            "intermediate": {"days": 2, "actions": ["react", "forward", "read"]},
            "ready":        {"days": 2, "actions": ["react", "send_message"]},
        },
    },
    "join_groups": {
        "total_days": 14,
        "tiers": {
            "fresh":        {"days": 2, "actions": ["profile_setup", "read"]},
            "basic":        {"days": 4, "actions": ["react", "read", "subscribe_channels"]},
            "intermediate": {"days": 4, "actions": ["join_group", "react", "read"]},
            "ready":        {"days": 4, "actions": ["join_group", "send_message"]},
        },
    },
    "cold_dm": {
        "total_days": 30,
        "tiers": {
            "fresh":        {"days": 5, "actions": ["profile_setup", "read", "subscribe_channels"]},
            "basic":        {"days": 8, "actions": ["react", "read", "cross_message_reply"]},
            "intermediate": {"days": 10, "actions": ["cross_message_reply", "react", "read"]},
            "ready":        {"days": 7, "actions": ["send_message", "react"]},
        },
    },
    "inviting": {
        "total_days": 45,
        "tiers": {
            "fresh":        {"days": 7, "actions": ["profile_setup", "read", "subscribe_channels"]},
            "basic":        {"days": 12, "actions": ["react", "cross_message_reply", "read"]},
            "intermediate": {"days": 14, "actions": ["join_group", "react", "cross_message_reply"]},
            "ready":        {"days": 12, "actions": ["invite_to_group", "send_message"]},
        },
    },
}

TIER_ORDER = ["fresh", "basic", "intermediate", "ready"]


def _tiers(use_case: str) -> dict:
    sched = WARMUP_SCHEDULES.get(use_case)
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
