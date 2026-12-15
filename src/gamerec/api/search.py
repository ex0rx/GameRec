"""Natural-language search over the configured game collection."""

import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from qdrant_client.http.exceptions import ApiException
from qdrant_client.models import Document
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.schemas.search import SearchGameResponse, SearchGamesResponse
from gamerec.schemas.title_suggestions import TitleSuggestionsResponse
from gamerec.services.discover_tags import detect_tag_intent
from gamerec.services.hybrid_search import hybrid_search_games
from gamerec.services.query_embedding_client import (
    EmbeddingServiceUnavailable,
    get_query_embedding,
)
from gamerec.services.search_filters import SearchFilters
from gamerec.services.search_query import (
    has_exact_search_title,
    has_query_operators,
    prepare_search_query,
    review_search_topic,
)
from gamerec.services.title_suggestions import get_title_suggestions

router = APIRouter(prefix="/search", tags=["search"])
logger = logging.getLogger(__name__)


@router.get("/games/suggest", response_model=TitleSuggestionsResponse)
async def suggest_game_titles(
    db: Annotated[AsyncSession, Depends(get_db)],
    q: Annotated[str, Query(max_length=500)] = "",
    limit: Annotated[int, Query(ge=1, le=8)] = 8,
) -> TitleSuggestionsResponse:
    try:
        suggestions = await get_title_suggestions(db, q, limit)
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("Title suggestions storage unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Title suggestions temporarily unavailable"
        ) from exc
    return TitleSuggestionsResponse(suggestions=suggestions)


@router.get("/games", response_model=SearchGamesResponse)
async def search_games(
    db: Annotated[AsyncSession, Depends(get_db)],
    query: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    genres: Annotated[list[str] | None, Query()] = None,
    categories: Annotated[list[str] | None, Query()] = None,
    release_year_from: Annotated[int | None, Query(ge=1, le=9999)] = None,
    release_year_to: Annotated[int | None, Query(ge=1, le=9999)] = None,
    min_reviews: Annotated[int | None, Query(ge=0)] = None,
) -> SearchGamesResponse:
    clean_query = query.strip()
    if not clean_query:
        raise HTTPException(status_code=422, detail="query must not be blank")
    try:
        filters = SearchFilters(
            genres=genres,
            categories=categories,
            release_year_from=release_year_from,
            release_year_to=release_year_to,
            min_reviews=min_reviews,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        review_topic = review_search_topic(clean_query)
        topic = review_topic or clean_query
        tag_intent = detect_tag_intent(
            topic, allow_cooperative_only=review_topic is not None
        )
        exact_title = (tag_intent is not None or review_topic is not None) and (
            await has_exact_search_title(db, clean_query)
        )
        if exact_title:
            tag_intent = None
            review_topic = None
            embedding_query = clean_query
        else:
            embedding_query = await prepare_search_query(db, topic)
        embedding = (
            Document(
                text=embedding_query, model="sentence-transformers/all-minilm-l6-v2"
            )
            if settings.query_embedding_provider == "qdrant"
            else await get_query_embedding(embedding_query)
        )
        client = get_qdrant_client()
        try:
            result = await hybrid_search_games(
                db,
                client,
                embedding,
                top_k=limit,
                filters=filters,
                tag_intent=tag_intent,
                prefer_review_quality=review_topic is not None,
                descriptive_query=(
                    None
                    if exact_title or has_query_operators(clean_query)
                    else clean_query
                ),
            )
        finally:
            await client.close()
    except EmbeddingServiceUnavailable as exc:
        logger.warning("Search embedding service unavailable")
        raise HTTPException(
            status_code=503, detail="Search temporarily unavailable"
        ) from exc
    except (ApiException, httpx.HTTPError, SQLAlchemyError, OSError, ValueError) as exc:
        logger.warning("Search storage unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Search temporarily unavailable"
        ) from exc

    games = [SearchGameResponse.model_validate(game) for game in result.ranked]
    return SearchGamesResponse(
        query=clean_query, total=len(games), limit=limit, games=games
    )
