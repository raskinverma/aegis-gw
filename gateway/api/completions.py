import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from gateway.core.auth import AuthenticatedKey, verify_api_key
from gateway.core.proxy import call_ollama
from gateway.schemas import ChatCompletionRequest, ChatCompletionResponse

router = APIRouter(prefix="/v1", tags=["Completions"])

@router.post("/chat/completions", response_model=ChatCompletionResponse)
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    api_key: AuthenticatedKey = Depends(verify_api_key),
):
    if body.stream:
        raise HTTPException(
            status_code=501,
            detail="Streaming is scheduled for Day 20",
        )
    try:
        return await call_ollama(request.app.state.http_client, body)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Upstream Ollama error: {exc}",
        )