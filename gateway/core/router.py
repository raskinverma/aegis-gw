from dataclasses import dataclass
from decimal import Decimal

from gateway.config import settings
from gateway.schemas import ChatCompletionRequest

LONG_PROMPT_THRESHOLD = 400
COMPLEXITY_KEYWORDS = (
    "```",
    "architect",
    "refactor",
    "debug",
    "implement",
    "step by step",
    "compare",
    "sql",
    "algorithm",
)


@dataclass(frozen=True)
class RoutingDecision:
    provider: str
    model: str
    reason: str


def route_request(payload: ChatCompletionRequest) -> RoutingDecision:
    if payload.model:
        if payload.model.startswith("gemini"):
            return RoutingDecision(
                provider="gemini",
                model=payload.model,
                reason="explicit_override",
            )
        return RoutingDecision(
            provider="ollama",
            model=payload.model,
            reason="explicit_override",
        )

    combined_text = " ".join(
        [m.content for m in payload.messages if m.role in ("user", "system")]
    )
    text_lower = combined_text.lower()

    if len(combined_text) >= LONG_PROMPT_THRESHOLD:
        return RoutingDecision(
            provider="gemini",
            model=settings.default_cloud_model,
            reason="long_prompt",
        )

    if any(keyword in text_lower for keyword in COMPLEXITY_KEYWORDS):
        return RoutingDecision(
            provider="gemini",
            model=settings.default_cloud_model,
            reason="complexity_keyword",
        )

    return RoutingDecision(
        provider="ollama",
        model=settings.default_local_model,
        reason="default_local",
    )


MODEL_RATES_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "gemma4:e2b": (Decimal("0"), Decimal("0")),
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.8-flash": (Decimal("1.50"), Decimal("7.50")),
}


def estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> Decimal:
    rates = MODEL_RATES_PER_1M.get(model)
    if rates is None:
        return Decimal("0.000000")

    input_rate, output_rate = rates

    safe_prompt = max(prompt_tokens, 0)
    safe_completion = max(completion_tokens, 0)

    raw_cost = (safe_prompt * input_rate + safe_completion * output_rate) / Decimal(
        "1_000_000"
    )

    return raw_cost.quantize(Decimal("0.000001"))
