"""On-demand explanations for an existing game and natural-language query."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.integrations.groq import ExplanationCapacityError, create_groq_client
from gamerec.integrations.ollama import (
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
    create_ollama_client,
)
from gamerec.schemas.explanation import (
    SearchExplanationRequest,
    SearchExplanationResponse,
)
from gamerec.services.explanation_cache import ExplanationCache, get_explanation_cache
from gamerec.services.explanation_context import get_search_explanation_context
from gamerec.services.search_explanation import generate_search_explanation

router = APIRouter(prefix="/explanations", tags=["explanations"])
logger = logging.getLogger(__name__)


@router.post("/search", response_model=SearchExplanationResponse)
async def explain_search_game(
    request: SearchExplanationRequest,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    cache: Annotated[ExplanationCache | None, Depends(get_explanation_cache)],
) -> SearchExplanationResponse:
    try:
        context = await get_search_explanation_context(
            db, request.steam_app_id, request.search_query
        )
    except SQLAlchemyError as exc:
        logger.warning("Explanation storage unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Explanation temporarily unavailable"
        ) from exc

    if context is None:
        raise HTTPException(status_code=404, detail="Game not found")

    cache_status = "BYPASS"
    cache_key = None
    if cache is not None and not context.insufficient_descriptive_evidence:
        cache_key = cache.key(context)
        cached, cache_status = await cache.get(cache_key)
        if cached is not None:
            response.headers["X-Explanation-Cache"] = "HIT"
            return SearchExplanationResponse(
                steam_app_id=context.steam_app_id,
                game_name=context.name,
                **cached.model_dump(),
            )

    try:
        create_client = (
            create_groq_client
            if settings.explanation_provider == "groq"
            else create_ollama_client
        )
        async with create_client() as client:
            generated = await generate_search_explanation(context, client)
    except ExplanationCapacityError as exc:
        raise HTTPException(
            status_code=429,
            detail="Explanations are temporarily at capacity",
            headers={"Retry-After": str(exc.retry_after)},
        ) from None
    except OllamaTimeoutError as exc:
        logger.warning("Explanation generation timed out")
        raise HTTPException(
            status_code=504, detail="Explanation generation timed out"
        ) from exc
    except OllamaUnavailableError as exc:
        logger.warning("Explanation model unavailable")
        raise HTTPException(
            status_code=503, detail="Explanation temporarily unavailable"
        ) from exc
    except OllamaResponseError as exc:
        logger.warning("Explanation model returned invalid output")
        raise HTTPException(
            status_code=502, detail="Invalid response from explanation service"
        ) from exc

    if cache is not None and cache_key is not None and cache_status == "MISS":
        await cache.put(cache_key, generated.explanation)
    response.headers["X-Explanation-Cache"] = cache_status
    return SearchExplanationResponse(
        steam_app_id=context.steam_app_id,
        game_name=context.name,
        **generated.explanation.model_dump(),
    )
