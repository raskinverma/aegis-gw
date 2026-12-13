import math
import time
import uuid
from dataclasses import dataclass

import redis.asyncio as redis


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int


async def check_rate_limit(
    redis_client: redis.Redis,
    api_key_id: int,
    limit_rpm: int,
    window_seconds: int = 60,
) -> RateLimitResult:
    now_ms = int(time.time() * 1000)
    window_ms = window_seconds * 1000
    window_start_ms = now_ms - window_ms

    key = f"ratelimit:key:{api_key_id}"
    member = f"{now_ms}:{uuid.uuid4().hex[:8]}"

    async with redis_client.pipeline(transaction=True) as pipe:
        pipe.zremrangebyscore(key, 0, window_start_ms)
        pipe.zcard(key)
        pipe.zadd(key, {member: now_ms})
        pipe.pexpire(key, window_ms)
        results = await pipe.execute()

    current_count = results[1]

    if current_count >= limit_rpm:
        await redis_client.zrem(key, member)
        oldest = await redis_client.zrange(key, 0, 0, withscores=True)
        if oldest:
            oldest_score_ms = oldest[0][1]
            wait_ms = oldest_score_ms + window_ms - now_ms
            retry_after = max(1, math.ceil(wait_ms / 1000))
        else:
            retry_after = 1
        return RateLimitResult(
            allowed=False,
            limit=limit_rpm,
            remaining=0,
            retry_after_seconds=retry_after,
        )

    remaining = max(0, limit_rpm - (current_count + 1))
    return RateLimitResult(
        allowed=True,
        limit=limit_rpm,
        remaining=remaining,
        retry_after_seconds=0,
    )
