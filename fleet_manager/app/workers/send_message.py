
from app.core.constants import TaskStatus
from app.services.stateless_manager import StatelessManager
from app.services.webhook_sender import WebhookSender


async def send_message(ctx, task_id: int) -> dict:
    db = ctx["db"]

    from sqlalchemy import select
    from app.db.models import Task as TaskModel

    stmt = select(TaskModel).where(TaskModel.id == task_id)
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()

    if not task:
        return {"error": "task_not_found"}

    if task.status != TaskStatus.QUEUED:
        return {"error": "task_not_queued"}

    task.status = TaskStatus.EXECUTING
    await db.commit()

    manager = StatelessManager()

    try:

        async def do_send(client, peer_id: int, text: str, reply_to: int = None):
            msg = await client.send_message(peer_id, text, reply_to_message_id=reply_to)
            return {"telegram_message_id": msg.id, "peer_id": peer_id}

        payload = task.payload
        result = await manager.execute(
            task.account_id,
            lambda c: do_send(
                c,
                payload["peer_id"],
                payload["text"],
                payload.get("reply_to_message_id"),
            ),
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
