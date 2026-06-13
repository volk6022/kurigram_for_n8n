from app.db.redis_client import peer_cache_set
from app.services.peer_resolver import PeerResolver
from app.workers.base_task import run_task


async def resolve_username(ctx, task_id: int) -> dict:
    def builder(payload):
        async def action(client):
            username = payload["username"]
            users = await client.get_users(username)
            if isinstance(users, (list, tuple)):
                user = users[0] if users else None  # empty => not a user (e.g. channel)
            else:
                user = users
            if not user:
                return None
            return {
                "peer_id": user.id,
                "username": username,
                "access_hash": int(getattr(user, "access_hash", 0) or 0),
            }

        return action

    async def post_process(db, redis, account, payload, result):
        if not result or result.get("peer_id") is None:
            return
        await PeerResolver().upsert_peer(
            db,
            peer_id=result["peer_id"],
            username=payload["username"],
            access_hash=result.get("access_hash", 0),
            account_id=account.id,
        )
        if redis is not None:
            await peer_cache_set(redis, payload["username"], result["peer_id"])

    return await run_task(ctx, task_id, builder, post_process=post_process)
