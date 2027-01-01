import asyncio
import logging
import time
import uuid
from decimal import Decimal

import httpx
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)

from gateway.config import settings
from gateway.core.auth import AuthenticatedKey, verify_api_key
from gateway.core.cache import (
    build_exact_cache_key,
    build_semantic_scope_key,
    get_exact_cached_response,
    get_semantic_cached_response,
    get_semantic_text,
    set_exact_cached_response,
    set_semantic_cached_response,
)
from gateway.core.embeddings import embed_text
from gateway.core.proxy import call_ollama
from gateway.core.rate_limiter import check_rate_limit
from gateway.db.logs import insert_request_log
from gateway.schemas import ChatCompletionRequest, ChatCompletionResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["Completions"])


@router.post("/chat/completions", response_model=ChatCompletionResponse)
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    http_response: Response,
    api_key: AuthenticatedKey = Depends(verify_api_key),
):
    start_time = time.perf_counter()
    request_id = uuid.uuid4()

    user_messages = [m.content for m in body.messages if m.role == "user"]
    prompt_preview = (
        user_messages[-1] if user_messages else body.messages[-1].content
    )[:120]
    target_model = body.model or settings.default_local_model

    if body.stream:
        raise HTTPException(
            status_code=501,
            detail="Streaming is scheduled for Day 20",
        )

    rate_limit = await check_rate_limit(
        redis_client=request.app.state.redis,
        api_key_id=api_key.id,
        limit_rpm=api_key.rate_limit_rpm,
    )

    if not rate_limit.allowed:
        logger.warning(
            "Rate limit exceeded (api_key_id=%s, request_id=%s)",
            api_key.id,
            request_id,
        )
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        await insert_request_log(
            request.app.state.db_pool,
            api_key_id=api_key.id,
            request_id=request_id,
            prompt_preview=prompt_preview,
            selected_model=target_model,
            provider="rate_limiter",
            latency_ms=latency_ms,
            status_code=429,
        )
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Try again later.",
            headers={
                "X-RateLimit-Limit": str(rate_limit.limit),
                "X-RateLimit-Remaining": "0",
                "Retry-After": str(rate_limit.retry_after_seconds),
                "X-Request-ID": str(request_id),
            },
        )

    http_response.headers["X-RateLimit-Limit"] = str(rate_limit.limit)
    http_response.headers["X-RateLimit-Remaining"] = str(rate_limit.remaining)

    cache_key = build_exact_cache_key(body, target_model)
    bypass_cache = "no-cache" in request.headers.get("cache-control", "").lower()

    cached_response = None
    if not bypass_cache:
        cached_response = await get_exact_cached_response(
            request.app.state.redis, cache_key
        )

    if cached_response is not None:
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        background_tasks.add_task(
            insert_request_log,
            request.app.state.db_pool,
            api_key_id=api_key.id,
            request_id=request_id,
            prompt_preview=prompt_preview,
            selected_model=cached_response.model,
            provider="cache",
            cache_hit=True,
            fallback_triggered=False,
            prompt_tokens=cached_response.usage.prompt_tokens,
            completion_tokens=cached_response.usage.completion_tokens,
            estimated_cost_usd=Decimal("0.000000"),
            latency_ms=latency_ms,
            status_code=200,
        )
        http_response.headers["X-Request-ID"] = str(request_id)
        http_response.headers["X-Cache"] = "HIT"
        return cached_response

    scope_key = None
    query_vec = None
    semantic_text = None
    if settings.semantic_cache_enabled:
        semantic_text = get_semantic_text(body, settings.semantic_max_prompt_bytes)

    if semantic_text is not None:
        try:
            query_vec = await asyncio.to_thread(embed_text, semantic_text)
            scope_key = build_semantic_scope_key(body, target_model, api_key.id)
        except Exception:
            logger.warning(
                "Embedding failed (request_id=%s)", request_id, exc_info=True
            )

    if query_vec is not None and not bypass_cache:
        match = await get_semantic_cached_response(
            request.app.state.redis,
            scope_key,
            query_vec,
            settings.semantic_similarity_threshold,
        )
        if match is not None:
            semantic_response, score = match
            logger.info(
                "Semantic cache hit (request_if=%s, similarity=%.4f)", request_id, score
            )
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            background_tasks.add_task(
                insert_request_log,
                request.app.state.db_pool,
                api_key_id=api_key.id,
                request_id=request_id,
                prompt_preview=prompt_preview,
                selected_model=semantic_response.model,
                provider="semantic_cache",
                cache_hit=True,
                fallback_triggered=False,
                prompt_tokens=semantic_response.usage.prompt_tokens,
                completion_tokens=semantic_response.usage.completion_tokens,
                estimated_cost_usd=Decimal("0.000000"),
                latency_ms=latency_ms,
                status_code=200,
            )
            http_response.headers["X-Request-ID"] = str(request_id)
            http_response.headers["X-Cache"] = "SEMANTIC-HIT"
            http_response.headers["X-Cache-Score"] = f"{score:.4f}"
            return semantic_response

    try:
        response = await call_ollama(request.app.state.http_client, body)
    except httpx.HTTPError:
        logger.exception("Upstream Ollama request failed (request_id=%s)", request_id)
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        await insert_request_log(
            request.app.state.db_pool,
            api_key_id=api_key.id,
            request_id=request_id,
            prompt_preview=prompt_preview,
            selected_model=target_model,
            provider="ollama",
            latency_ms=latency_ms,
            status_code=502,
        )
        raise HTTPException(
            status_code=502,
            detail="Upstream model provider error",
            headers={"X-Request-ID": str(request_id)},
        ) from None

    if response.choices and response.choices[0].message.content:
        await set_exact_cached_response(request.app.state.redis, cache_key, response)
        if query_vec is not None:
            await set_semantic_cached_response(
                request.app.state.redis, scope_key, query_vec, response
            )
    http_response.headers["X-Cache"] = "MISS"

    latency_ms = int((time.perf_counter() - start_time) * 1000)
    background_tasks.add_task(
        insert_request_log,
        request.app.state.db_pool,
        api_key_id=api_key.id,
        request_id=request_id,
        prompt_preview=prompt_preview,
        selected_model=response.model,
        provider="ollama",
        cache_hit=False,
        fallback_triggered=False,
        prompt_tokens=response.usage.prompt_tokens,
        completion_tokens=response.usage.completion_tokens,
        estimated_cost_usd=Decimal("0.000000"),
        latency_ms=latency_ms,
        status_code=200,
    )
    http_response.headers["X-Request-ID"] = str(request_id)
    return response
