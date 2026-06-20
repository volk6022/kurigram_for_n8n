import json
from typing import Optional

import redis.asyncio as redis

from app.core.config import get_settings


_redis_client: Optional[redis.Redis] = None


async def get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis_client


async def peer_cache_get(redis_client: redis.Redis, username: str) -> Optional[int]:
    key = f"u2p:{username}"
    peer_id_str = await redis_client.get(key)
    if peer_id_str:
        return int(peer_id_str)
    return None


async def peer_cache_set(
    redis_client: redis.Redis, username: str, peer_id: int, ttl: int = 86400
) -> None:
    key = f"u2p:{username}"
    await redis_client.setex(key, ttl, str(peer_id))


async def rate_limit_increment(
    redis_client: redis.Redis, key: str, ttl: int = 86400
) -> int:
    full_key = f"rate:{key}"
    count = await redis_client.incr(full_key)
    if count == 1:
        await redis_client.expire(full_key, ttl)
    return count


async def chat_info_cache_get(
    redis_client: redis.Redis, username: str
) -> Optional[dict]:
    """Cached `get_chat_info` result (§4.5; bursty, re-runnable enrichment)."""
    key = f"chatinfo:{username.lower()}"
    raw = await redis_client.get(key)
    if raw:
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None
    return None


async def chat_info_cache_set(
    redis_client: redis.Redis, username: str, info: dict, ttl: int = 604800
) -> None:
    key = f"chatinfo:{username.lower()}"
    await redis_client.setex(key, ttl, json.dumps(info, default=str))


async def proxy_health_set(
    redis_client: redis.Redis, proxy_id: int, is_healthy: bool, ttl: int = 3600
) -> None:
    key = f"proxy:health:{proxy_id}"
    await redis_client.setex(key, ttl, "1" if is_healthy else "0")


async def proxy_health_get(redis_client: redis.Redis, proxy_id: int) -> bool:
    key = f"proxy:health:{proxy_id}"
    value = await redis_client.get(key)
    return value == "1"


async def watcher_shard_set(
    redis_client: redis.Redis, process_id: int, account_ids: list[int]
) -> None:
    key = f"watcher:shard:{process_id}"
    await redis_client.setex(key, 7200, json.dumps(account_ids))


async def watcher_shard_get(
    redis_client: redis.Redis, process_id: int
) -> Optional[list[int]]:
    key = f"watcher:shard:{process_id}"
    value = await redis_client.get(key)
    if value:
        return json.loads(value)
    return None


async def watcher_shard_list_all(redis_client: redis.Redis) -> dict[int, list[int]]:
    keys = []
    async for key in redis_client.scan_iter(match="watcher:shard:*"):
        keys.append(key)
    result = {}
    for key in keys:
        process_id = int(key.split(":")[-1])
        value = await redis_client.get(key)
        if value:
            result[process_id] = json.loads(value)
    return result
