from contextlib import asynccontextmanager
from fastapi import FastAPI

from app.core.config import get_settings
from app.core import logging as app_logging
from app.api.v1 import actions, fleet


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate()

    try:
        from app.db.session import get_engine
        from app.db.models import Base

        engine = get_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            app.state.db_connected = True
    except Exception as e:
        app.state.db_connected = False
        app_logging.get_logger("startup").warning(f"db_not_connected: {e}")

    try:
        from app.db.redis_client import get_redis

        redis = await get_redis()
        await redis.ping()
        app.state.redis_connected = True
    except Exception as e:
        app.state.redis_connected = False
        app_logging.get_logger("startup").warning(f"redis_not_connected: {e}")

    app_logging.get_logger("startup").info("application_started")

    yield

    app_logging.get_logger("shutdown").info("application_shutting_down")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Telegram Fleet Orchestrator", version="2.0.0", lifespan=lifespan
    )

    app.include_router(actions.router)
    app.include_router(fleet.router)

    return app


app = create_app()


__all__ = ["app", "create_app"]
