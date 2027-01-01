import base64
import hashlib
import json
import logging
import time

import numpy as np
import redis.asyncio as redis
from pydantic import ValidationError

from gateway.core.embeddings import bytes_to_vector, cosine_similarity, vector_to_bytes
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


def get_semantic_text(payload: ChatCompletionRequest, max_bytes: int) -> str | None:
    turns = [m for m in payload.messages if m.role != "system"]
    if len(turns) != 1 or turns[0].role != "user":
        return None

    text = turns[0].content.strip()
    if not text or len(text.encode("utf-8")) > max_bytes:
        return None
    return text


def build_semantic_scope_key(
    payload: ChatCompletionRequest, resolved_model: str, api_key_id: int
) -> str:
    scope = {
        "api_key_id": api_key_id,
        "model": resolved_model,
        "temperature": payload.temperature,
        "max_tokens": payload.max_tokens,
        "system": [m.content for m in payload.messages if m.role == "system"],
    }
    raw = json.dumps(scope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"cache:semantic:{hashlib.sha256(raw).hexdigest()}"


SEMANTIC_CACHE_TTL_SECONDS = 3600
SEMANTIC_CACHE_MAX_ENTRIES = 100


async def set_semantic_cached_response(
    redis_client: redis.Redis,
    scope_key: str,
    query_vec: np.ndarray,
    response_data: ChatCompletionResponse,
) -> None:
    try:
        entry = json.dumps(
            {
                "created_at": time.time(),
                "embedding_b64": base64.b64encode(vector_to_bytes(query_vec)).decode(
                    "ascii"
                ),
                "response": response_data.model_dump(),
            }
        )
        async with redis_client.pipeline(transaction=True) as pipe:
            pipe.lpush(scope_key, entry)
            pipe.ltrim(scope_key, 0, SEMANTIC_CACHE_MAX_ENTRIES - 1)
            pipe.expire(scope_key, SEMANTIC_CACHE_TTL_SECONDS)
            await pipe.execute()
    except Exception:
        logger.warning("Semantic cache write failed", exc_info=True)


async def get_semantic_cached_response(
    redis_client: redis.Redis,
    scope_key: str,
    query_vec: np.ndarray,
    threshold: float,
) -> tuple[ChatCompletionResponse, float] | None:
    try:
        entries = await redis_client.lrange(
            scope_key, 0, SEMANTIC_CACHE_MAX_ENTRIES - 1
        )
    except Exception:
        logger.warning("Semantic cache read failed", exc_info=True)
        return None

    best_response, best_score = None, -1.0
    oldest_allowed = time.time() - SEMANTIC_CACHE_TTL_SECONDS

    for raw in entries:
        try:
            entry = json.loads(raw)
            if entry["created_at"] < oldest_allowed:
                continue
            cached_vec = bytes_to_vector(base64.b64decode(entry["embedding_b64"]))
            score = cosine_similarity(query_vec, cached_vec)
            if score > best_score:
                best_response = ChatCompletionResponse.model_validate(entry["response"])
                best_score = score
        except Exception:
            logger.warning("Skipping bad semantic cache entry", exc_info=True)
            continue

    if best_response is None or best_score < threshold:
        return None
    return best_response, best_score
