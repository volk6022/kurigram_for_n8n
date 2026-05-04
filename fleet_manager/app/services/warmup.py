from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.core.constants import WarmupTier


@dataclass
class WarmupConfig:
    tier: str
    days_min: int
    actions: list[str]


WARMUP_SCHEDULES = {
    "reactions": {
        "fresh": WarmupConfig(
            "fresh", 3, ["profile_view", "channel_subscribe", "react"]
        ),
        "basic": WarmupConfig(
            "basic", 7, ["profile_view", "channel_subscribe", "react", "send_message"]
        ),
        "intermediate": WarmupConfig(
            "intermediate", 14, ["profile_view", "react", "send_message"]
        ),
        "ready": WarmupConfig("ready", 21, ["send_message", "join_group"]),
    },
    "join_groups": {
        "fresh": WarmupConfig("fresh", 3, ["profile_view"]),
        "basic": WarmupConfig("basic", 7, ["profile_view", "channel_subscribe"]),
        "intermediate": WarmupConfig(
            "intermediate", 14, ["channel_subscribe", "join_group"]
        ),
        "ready": WarmupConfig("ready", 21, ["join_group"]),
    },
    "cold_dm": {
        "fresh": WarmupConfig("fresh", 7, ["profile_view"]),
        "basic": WarmupConfig("basic", 14, ["profile_view", "react"]),
        "intermediate": WarmupConfig("intermediate", 21, ["react", "send_message"]),
        "ready": WarmupConfig("ready", 30, ["send_message"]),
    },
    "inviting": {
        "fresh": WarmupConfig("fresh", 3, ["profile_view"]),
        "basic": WarmupConfig("basic", 7, ["profile_view", "channel_subscribe"]),
        "intermediate": WarmupConfig(
            "intermediate", 14, ["channel_subscribe", "invite_to_group"]
        ),
        "ready": WarmupConfig("ready", 21, ["invite_to_group"]),
    },
}


class WarmupPipeline:
    def get_allowed_actions(self, account) -> list[str]:
        use_case = account.use_case
        tier = account.warmup_tier

        if use_case not in WARMUP_SCHEDULES:
            return []

        schedule = WARMUP_SCHEDULES[use_case]

        if tier not in schedule:
            return []

        return schedule[tier].actions

    async def advance_tier_if_due(self, account, db, webhook_sender) -> Optional[str]:
        if account.warmup_day < 0 or account.warmup_tier == WarmupTier.READY:
            return None

        use_case = account.use_case
        schedule = WARMUP_SCHEDULES.get(use_case, {})

        tier_order = ["fresh", "basic", "intermediate", "ready"]
        current_idx = (
            tier_order.index(account.warmup_tier)
            if account.warmup_tier in tier_order
            else 0
        )

        for idx in range(current_idx, len(tier_order)):
            check_tier = tier_order[idx]
            if check_tier in schedule:
                config = schedule[check_tier]
                if account.warmup_day >= config.days_min:
                    new_tier = check_tier
                else:
                    break
        else:
            new_tier = check_tier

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
            if self._would_form_ring(source_account_id, candidate, db):
                continue
            return candidate

        return available[0] if available else None

    def _would_form_ring(self, source: int, target: int, db) -> bool:
        from sqlalchemy import select
        from app.db.models import WarmupCrossPair
        from collections import deque

        graph = {source: set()}

        stmt = select(WarmupCrossPair).where(
            WarmupCrossPair.source_account_id.in_([source, target])
        )
        result = db.execute(stmt)
        pairs = result.scalars().all()

        for pair in pairs:
            if pair.source_account_id not in graph:
                graph[pair.source_account_id] = set()
            graph[pair.source_account_id].add(pair.target_account_id)

        visited = set()
        queue = deque([target])

        while queue:
            current = queue.popleft()
            if current == source:
                return True
            if current in visited:
                continue
            visited.add(current)

            if current in graph:
                for neighbor in graph[current]:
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
