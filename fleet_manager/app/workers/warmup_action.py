from app.core.constants import TaskStatus
from app.services.stateless_manager import StatelessManager
from app.services.webhook_sender import WebhookSender


async def warmup_action(ctx, task_id: int) -> dict:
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
        action = task.payload.get("action", "profile_view")

        async def do_action(client):
            if action == "profile_view":
                return {"action": "profile_view"}
            elif action == "channel_subscribe":
                return {"action": "channel_subscribe"}
            elif action == "react":
                return {"action": "react"}
            return {"action": action}

        result = await manager.execute(task.account_id, do_action, db)

        task.status = TaskStatus.COMPLETE
        task.result = result
        await db.commit()

        if task.webhook_url:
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

        if task.webhook_url:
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
