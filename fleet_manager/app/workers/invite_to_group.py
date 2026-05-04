from app.core.constants import TaskStatus
from app.db.redis_client import peer_cache_get, get_redis
from app.services.stateless_manager import StatelessManager
from app.services.webhook_sender import WebhookSender


async def invite_to_group(ctx, task_id: int) -> dict:
    db = ctx["db"]

    from sqlalchemy import select
    from app.db.models import Task as TaskModel

    stmt = select(TaskModel).where(TaskModel.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        return {"error": "task_not_found"}

    task.status = TaskStatus.EXECUTING
    await db.commit()

    manager = StatelessManager()

    try:

        async def do_invite(client, group_username: str, user_peer_id: int):
            redis_conn = await get_redis()

            group_peer_id = await peer_cache_get(redis_conn, group_username)
            if not group_peer_id:
                users = await client.get_users(group_username)
                group_peer_id = users[0].id

            user_peer_id = await peer_cache_get(redis_conn, f"user:{user_peer_id}")

            chat = await client.add_chat_members(group_peer_id, user_peer_id)
            return {"chat_id": chat.id, "user_peer_id": user_peer_id}

        payload = task.payload
        result = await manager.execute(
            task.account_id,
            lambda c: do_invite(c, payload["group_username"], payload["user_peer_id"]),
            db,
        )

        task.status = TaskStatus.COMPLETE
        task.result = result
        await db.commit()

        await WebhookSender().send(
            delivery_id=task.id,
            url=task.webhook_url,
            payload={
                "event": "task_complete",
                "task_id": task.external_id,
                "result": result,
            },
        )

        return result

    except Exception as e:
        task.status = TaskStatus.FAILED
        task.error_code = str(type(e).__name__)
        await db.commit()

        await WebhookSender().send(
            delivery_id=task.id,
            url=task.webhook_url,
            payload={
                "event": "task_failed",
                "task_id": task.external_id,
                "error_code": task.error_code,
            },
        )

        return {"error": str(e)}
