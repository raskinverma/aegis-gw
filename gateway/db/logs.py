import logging
import uuid
from decimal import Decimal

import asyncpg

logger = logging.getLogger(__name__)


async def insert_request_log(
    db_pool: asyncpg.Pool,
    *,
    api_key_id: int | None,
    request_id: uuid.UUID,
    prompt_preview: str,
    selected_model: str,
    provider: str,
    cache_hit: bool = False,
    fallback_triggered: bool = False,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    estimated_cost_usd: Decimal = Decimal("0.000000"),
    latency_ms: int,
    status_code: int,
) -> None:
    try:
        async with db_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO request_logs(
                    api_key_id,
                    request_id,
                    prompt_preview,
                    selected_model,
                    provider,
                    cache_hit,
                    fallback_triggered,
                    prompt_tokens,
                    completion_tokens,
                    estimated_cost_usd,
                    latency_ms,
                    status_code
                )
                VALUES($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                """,
                api_key_id,
                request_id,
                prompt_preview,
                selected_model,
                provider,
                cache_hit,
                fallback_triggered,
                prompt_tokens,
                completion_tokens,
                estimated_cost_usd,
                latency_ms,
                status_code,
            )
    except Exception:
        logger.exception("Failed to insert request log (request_id=%s)", request_id)
