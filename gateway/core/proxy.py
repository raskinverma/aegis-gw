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
