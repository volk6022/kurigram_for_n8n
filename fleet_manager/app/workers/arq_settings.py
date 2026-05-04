from arq.connections import RedisSettings

from app.core.config import get_settings
from app.workers.send_message import send_message
from app.workers.join_group import join_group
from app.workers.react import react
from app.workers.resolve_username import resolve_username
from app.workers.invite_to_group import invite_to_group
from app.workers.warmup_action import warmup_action

FUNCTIONS = [
    send_message,
    join_group,
    react,
    resolve_username,
    invite_to_group,
    warmup_action,
]

settings = get_settings()


async def on_startup(ctx):
    from app.db import redis_client as redis_helpers

    redis_conn = await redis_helpers.get_redis()
    return {"redis": redis_conn}


async def on_shutdown(ctx):
    if "redis" in ctx:
        await ctx["redis"].close()


class WorkerSettings:
    max_jobs = 10
    job_timeout = 300
    keep_result = 3600
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    on_startup = on_startup
    on_shutdown = on_shutdown
    functions = FUNCTIONS
