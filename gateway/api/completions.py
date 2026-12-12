import time
import uuid
from decimal import Decimal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from gateway.config import settings
from gateway.core.auth import AuthenticatedKey, verify_api_key
from gateway.core.proxy import call_ollama
from gateway.db.logs import insert_request_log
from gateway.schemas import ChatCompletionRequest, ChatCompletionResponse

router = APIRouter(prefix="/v1", tags=["Completions"])

@router.post("/chat/completions", response_model=ChatCompletionResponse)
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    background_tasks: BackgroundTasks,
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
    try:
        response = await call_ollama(request.app.state.http_client, body)
    except httpx.HTTPError as exc:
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
            detail=f"Upstream Ollama error: {exc}",
        )
    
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
    return response