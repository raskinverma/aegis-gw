import httpx
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from gateway.db.connection import create_db_pool, create_redis_client
from gateway.api.completions import router as completions_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_pool = await create_db_pool()
    app.state.redis = await create_redis_client()
    app.state.http_client = httpx.AsyncClient(timeout=60.0)

    yield

    await app.state.http_client.aclose()
    await app.state.db_pool.close()
    await app.state.redis.aclose()

app = FastAPI(title = "AegisGW", version = "0.1.0", lifespan = lifespan)
app.include_router(completions_router)

@app.get("/health")
async def health(request: Request):
    try:
        async with request.app.state.db_pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        
        await request.app.state.redis.ping()

        return {"status" : "healthy", "postgres" : "ok", "redis" : "ok"}
    except Exception as exc:
        raise HTTPException(
            status_code = 503,
            detail = f"Dependency unhealthy: {exc}"
        )