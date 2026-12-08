import asyncpg
import redis.asyncio as redis
from gateway.config import settings

async def create_db_pool() -> asyncpg.Pool:
    pool = await asyncpg.create_pool(
        dsn = settings.postgres_dsn,
        min_size = 2,
        max_size = 10,
        command_timeout = 10.0,
    )
    return pool

async def create_redis_client() -> redis.Redis:
    client = redis.from_url(
        settings.redis_url,
        encoding = "utf-8",
        decode_responses = True,
    )
    await client.ping()
    return client