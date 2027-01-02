import asyncio
import logging
import random
import time
import uuid

import httpx

from gateway.config import settings
from gateway.schemas import (
    ChatChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChoiceMessage,
    UsageStats,
)

logger = logging.getLogger(__name__)

CLOUD_TIMEOUT = httpx.Timeout(
    connect=5.0,
    read=30.0,
    write=5.0,
    pool=5.0,
)

LOCAL_TIMEOUT = httpx.Timeout(
    connect=5.0,
    read=60.0,
    write=5.0,
    pool=5.0,
)


async def call_ollama(
    http_client: httpx.AsyncClient,
    payload: ChatCompletionRequest,
) -> ChatCompletionResponse:
    target_model = payload.model or settings.default_local_model

    request_body = {
        "model": target_model,
        "messages": [m.model_dump() for m in payload.messages],
        "temperature": payload.temperature,
        "stream": False,
    }
    if payload.max_tokens is not None:
        request_body["max_tokens"] = payload.max_tokens

    resp = await http_client.post(
        f"{settings.ollama_base_url}/chat/completions",
        json=request_body,
        timeout=LOCAL_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()

    choice = data["choices"][0]
    message = choice.get("message", {})
    usage = data.get("usage", {})

    return ChatCompletionResponse(
        id=data.get("id", f"chatcmpl-{uuid.uuid4().hex}"),
        created=data.get("created", int(time.time())),
        model=data.get("model", target_model),
        choices=[
            ChatChoice(
                index=0,
                message=ChoiceMessage(
                    role=message.get("role", "assistant"),
                    content=message.get("content") or "",
                ),
                finish_reason=choice.get("finish_reason", "stop"),
            )
        ],
        usage=UsageStats(
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            total_tokens=usage.get("total_tokens", 0),
        ),
    )


async def call_gemini(
    http_client: httpx.AsyncClient,
    payload: ChatCompletionRequest,
    model: str | None = None,
) -> ChatCompletionResponse:

    if not settings.gemini_api_key:
        raise RuntimeError("gemini API key not configured")

    target_model = model or settings.default_cloud_model

    request_body = {
        "model": target_model,
        "messages": [m.model_dump() for m in payload.messages],
        "stream": False,
    }

    if payload.max_tokens is not None:
        request_body["max_tokens"] = payload.max_tokens

    if payload.temperature is not None:
        request_body["temperature"] = payload.temperature

    resp = await _post_with_retry(
        http_client,
        f"{settings.gemini_base_url}/chat/completions",
        json_body=request_body,
        headers={
            "Authorization": f"Bearer {settings.gemini_api_key}",
        },
        timeout=CLOUD_TIMEOUT,
    )
    data = resp.json()

    return ChatCompletionResponse.model_validate(data)


RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


async def _post_with_retry(
    http_client: httpx.AsyncClient,
    url: str,
    json_body: dict,
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    max_retries: int = 2,
    base_delay: float = 0.5,
) -> httpx.Response:
    for attempt in range(max_retries + 1):
        try:
            response = await http_client.post(
                url,
                json=json_body,
                headers=headers,
                timeout=timeout,
            )

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < max_retries:
                logger.warning(
                    "Temporary HTTP %s from %s (attempt %d/%d)",
                    response.status_code,
                    url,
                    attempt + 1,
                    max_retries + 1,
                )
            else:
                response.raise_for_status()
                return response

        except (
            httpx.ConnectError,
            httpx.ConnectTimeout,
            httpx.RemoteProtocolError,
        ) as exc:
            if attempt >= max_retries:
                raise
            logger.warning(
                "Connection error calling %s (attempt %d/%d): %s",
                url,
                attempt + 1,
                max_retries + 1,
                exc,
            )

        delay = base_delay * (2**attempt) + random.uniform(0, 0.2)
        logger.warning("Retrying in %.2fs", delay)
        await asyncio.sleep(delay)

    raise RuntimeError("Exhausted all retries")
