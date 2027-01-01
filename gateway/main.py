import asyncio
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request

from gateway.api.completions import router as completions_router
from gateway.config import settings
from gateway.core.embeddings import _get_model
from gateway.db.connection import create_db_pool, create_redis_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_pool = await create_db_pool()
    app.state.redis = await create_redis_client()
    app.state.http_client = httpx.AsyncClient(timeout=60.0)
    if settings.semantic_cache_enabled:
        await asyncio.to_thread(_get_model)
        logger.info("Semantic cache model loaded")

    yield

    await app.state.http_client.aclose()
    await app.state.db_pool.close()
    await app.state.redis.aclose()


app = FastAPI(title="AegisGW", version="0.1.0", lifespan=lifespan)
app.include_router(completions_router)


@app.get("/health")
async def health(request: Request):
    try:
        async with request.app.state.db_pool.acquire() as conn:
            await conn.fetchval("SELECT 1")

        await request.app.state.redis.ping()

        return {"status": "healthy", "postgres": "ok", "redis": "ok"}
    except Exception:
        logger.exception("Health check dependency failure")
        raise HTTPException(
            status_code=503,
            detail="Service unavailable: dependency check failed",
        ) from None
