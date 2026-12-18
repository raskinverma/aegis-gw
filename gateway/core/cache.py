import hashlib
import json
import logging

import redis.asyncio as redis
from pydantic import ValidationError

from gateway.schemas import ChatCompletionRequest, ChatCompletionResponse

logger = logging.getLogger(__name__)

EXACT_CACHE_TTL_SECONDS = 3600


def build_exact_cache_key(payload: ChatCompletionRequest, resolved_model: str) -> str:
    canonical_payload = {
        "model": resolved_model,
        "temperature": payload.temperature,
        "max_tokens": payload.max_tokens,
        "messages": [msg.model_dump() for msg in payload.messages],
    }
    raw_bytes = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return f"cache:exact:{digest}"


async def get_exact_cached_response(
    redis_client: redis.Redis,
    cache_key: str,
) -> ChatCompletionResponse | None:
    try:
        cached_raw = await redis_client.get(cache_key)
        if cached_raw is None:
            return None
        return ChatCompletionResponse.model_validate_json(cached_raw)
    except (redis.RedisError, ValidationError):
        logger.warning("Exact cache read failed (key=%s)", cache_key, exc_info=True)
        return None


async def set_exact_cached_response(
    redis_client: redis.Redis,
    cache_key: str,
    response_data: ChatCompletionResponse,
    ttl_seconds: int = EXACT_CACHE_TTL_SECONDS,
) -> None:
    try:
        await redis_client.setex(
            cache_key,
            ttl_seconds,
            response_data.model_dump_json(),
        )
    except redis.RedisError:
        logger.warning("Exact cache write failed (key=%s)", cache_key, exc_info=True)
