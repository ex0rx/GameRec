"""Read-only recommendations using stored library and preference evidence."""

import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from qdrant_client.http.exceptions import ApiException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.api.auth import get_current_user
from gamerec.core.auth_security import require_account_owner, require_trusted_origin
from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.integrations.groq import ExplanationCapacityError, create_groq_client
from gamerec.integrations.ollama import (
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
    create_ollama_client,
)
from gamerec.models.user import User
from gamerec.schemas.recommendation import (
    RecommendationRequest,
    RecommendationResponse,
    RecommendedGameResponse,
)
from gamerec.schemas.recommendation_explanation import (
    RecommendationExplanationRequest,
    RecommendationExplanationResponse,
)
from gamerec.services.personalised_recommendation import get_user_recommendations
from gamerec.services.recommendation_explanation import (
    generate_recommendation_explanation,
    get_recommendation_explanation_context,
)
from gamerec.services.user_game_preferences import UserNotFoundError

router = APIRouter(prefix="/recommendations", tags=["recommendations"])
logger = logging.getLogger(__name__)


@router.post("/explanations", response_model=RecommendationExplanationResponse)
async def explain_recommendation(
    body: RecommendationExplanationRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RecommendationExplanationResponse:
    require_trusted_origin(request)
    try:
        context = await get_recommendation_explanation_context(
            db, current_user.steamid64, body.steam_app_id
        )
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="Recommendation no longer available"
        ) from exc
    except (SQLAlchemyError, ApiException, httpx.HTTPError, OSError) as exc:
        logger.warning(
            "Recommendation explanation dependencies unavailable (%s)",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=503, detail="Explanation temporarily unavailable"
        ) from exc
    if context is None:
        raise HTTPException(
            status_code=404, detail="Recommendation no longer available"
        )
    try:
        create_client = (
            create_groq_client
            if settings.explanation_provider == "groq"
            else create_ollama_client
        )
        async with create_client() as client:
            return await generate_recommendation_explanation(context, client)
    except ExplanationCapacityError as exc:
        raise HTTPException(
            status_code=429,
            detail="Explanations are temporarily at capacity",
            headers={"Retry-After": str(exc.retry_after)},
        ) from None
    except OllamaTimeoutError as exc:
        logger.warning("Recommendation explanation generation timed out")
        raise HTTPException(
            status_code=504, detail="Explanation generation timed out"
        ) from exc
    except OllamaUnavailableError as exc:
        logger.warning("Recommendation explanation model unavailable")
        raise HTTPException(
            status_code=503, detail="Explanation temporarily unavailable"
        ) from exc
    except OllamaResponseError as exc:
        logger.warning("Recommendation explanation model returned invalid output")
        raise HTTPException(
            status_code=502, detail="Invalid response from explanation service"
        ) from exc


@router.post("", response_model=RecommendationResponse)
async def recommend_games(
    request: RecommendationRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RecommendationResponse:
    require_account_owner(current_user.steamid64, request.steamid64)
    try:
        ranked = await get_user_recommendations(
            db, current_user.steamid64, limit=request.limit
        )
    except UserNotFoundError as exc:
        raise HTTPException(status_code=404, detail="User not found") from exc
    except (SQLAlchemyError, ApiException, httpx.HTTPError, OSError) as exc:
        # Exception text/tracebacks may contain SQL parameters or account IDs.
        logger.warning(
            "Recommendation dependencies unavailable (%s)", type(exc).__name__
        )
        raise HTTPException(
            status_code=503, detail="Recommendations temporarily unavailable"
        ) from exc

    games = [RecommendedGameResponse.model_validate(game) for game in ranked]
    return RecommendationResponse(total=len(games), limit=request.limit, games=games)
