"""Bounded lexical retrieval and hybrid fusion for the Phase B benchmark."""

import re
from dataclasses import dataclass
from typing import Literal

from qdrant_client import AsyncQdrantClient
from sqlalchemy import Select, func, literal_column, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import (
    Game,
    game_search_document,
    game_search_non_title_document,
)
from gamerec.services.hybrid_search import RankedSearchGame
from gamerec.services.hybrid_user_recommendation import (
    calculate_popularity_scores,
    calculate_review_quality,
    filter_eligible_candidates,
    get_candidate_ranking_metadata,
    get_total_max_reviews,
)
from gamerec.services.search_filters import (
    SearchFilters,
    matches_search_filters,
    validate_search_filters,
)
from gamerec.services.semantic_search import (
    MAX_SEARCH_RESULTS,
    search_games_by_embedding,
)
from gamerec.services.vector_store import SimilarGame

LEXICAL_CANDIDATES = 200
REVIEW_FLOOR = 100
RRF_CONSTANT = 60
_FPS = re.compile(r"\bfps\b", re.IGNORECASE)
_SHORT_GENRE = re.compile(
    r"\b(?:fps|tps|shooter|rpg|mmorpg|soulslike|roguelike|roguelite|"
    r"metroidvania|survival|crafting)\b",
    re.IGNORECASE,
)
_ENGLISH = literal_column("'english'::regconfig")


@dataclass(frozen=True)
class LexicalSearchResult:
    candidates: list[SimilarGame]
    exact_title_ids: frozenset[int]


@dataclass(frozen=True)
class ExperimentalSearchResult:
    ranked: list[RankedSearchGame]
    lexical_candidates: list[SimilarGame]
    semantic_candidates: list[SimilarGame]
    lexical_eligible_ids: frozenset[int]
    semantic_eligible_ids: frozenset[int]
    eligible_ids: frozenset[int]
    retrieved_ids: frozenset[int]
    exact_title_ids: frozenset[int]


def lexical_query_text(query: str) -> str:
    if any(quote in query for quote in ('"', "“", "”")):
        return query
    return _FPS.sub("first person shooter", query)


def lexical_candidates_statement(
    query: str, limit: int = LEXICAL_CANDIDATES, min_total_reviews: int = REVIEW_FLOOR
) -> Select:
    clean = query.strip()
    if not clean:
        raise ValueError("query must not be blank")
    if type(limit) is not int or not 1 <= limit <= LEXICAL_CANDIDATES:
        raise ValueError(f"lexical limit must be between 1 and {LEXICAL_CANDIDATES}")
    if type(min_total_reviews) is not int or min_total_reviews < 0:
        raise ValueError("min_total_reviews must be a non-negative integer")

    title = func.lower(Game.name)
    matches_exact = title == clean.lower()
    # Keep the indexed prefix predicate used by the Phase A title safeguard.
    exact = select(
        Game.steam_app_id,
        Game.name,
        literal_column("0.0").label("score"),
        literal_column("true").label("exact_title"),
    ).where(
        Game.total_reviews >= min_total_reviews,
        matches_exact,
        title.startswith(clean.lower(), autoescape=True),
    )

    query_vector = func.plainto_tsquery(_ENGLISH, lexical_query_text(clean))
    document = game_search_document()
    matches_document = document.bool_op("@@")(query_vector)
    guards = [matches_document, ~matches_exact]
    if len(clean.split()) <= 4 and _SHORT_GENRE.search(clean):
        guards.append(game_search_non_title_document().bool_op("@@")(query_vector))

    # Keep the partial-index predicate literal even in generic PostgreSQL plans.
    review_bound = (
        literal_column("100")
        if min_total_reviews == REVIEW_FLOOR
        else min_total_reviews
    )
    lexical = select(
        Game.steam_app_id,
        Game.name,
        func.ts_rank_cd(document, query_vector).label("score"),
        literal_column("false").label("exact_title"),
    ).where(Game.total_reviews >= review_bound, *guards)
    candidates = union_all(exact, lexical).subquery()
    return (
        select(candidates)
        .order_by(
            candidates.c.exact_title.desc(),
            candidates.c.score.desc(),
            candidates.c.steam_app_id,
        )
        .limit(limit)
        .execution_options(autoflush=False)
    )


async def retrieve_lexical_candidates(
    db: AsyncSession,
    query: str,
    limit: int = LEXICAL_CANDIDATES,
    min_total_reviews: int = REVIEW_FLOOR,
) -> LexicalSearchResult:
    statement = lexical_candidates_statement(query, limit, min_total_reviews)
    rows = (await db.execute(statement)).all()
    candidates = [
        {"steam_app_id": row.steam_app_id, "name": row.name, "score": float(row.score)}
        for row in rows
    ]
    exact_title_ids = frozenset(row.steam_app_id for row in rows if row.exact_title)
    return LexicalSearchResult(candidates, exact_title_ids)


def reciprocal_rank_fusion(
    lexical_ids: list[int], semantic_ids: list[int]
) -> dict[int, float]:
    """Equal weights with missing sources contributing zero; maximum score is one."""
    pooled: dict[int, float] = {}
    for source in (lexical_ids, semantic_ids):
        for rank, app_id in enumerate(dict.fromkeys(source), 1):
            pooled[app_id] = pooled.get(app_id, 0.0) + (
                (RRF_CONSTANT + 1) / (2 * (RRF_CONSTANT + rank))
            )
    return pooled


async def experimental_search_games(
    db: AsyncSession,
    client: AsyncQdrantClient,
    query: str,
    query_embedding: list[float] | None,
    *,
    mode: Literal["lexical", "hybrid"],
    top_k: int = 20,
    candidate_k: int = MAX_SEARCH_RESULTS,
    lexical_k: int = LEXICAL_CANDIDATES,
    filters: SearchFilters | None = None,
) -> ExperimentalSearchResult:
    if type(top_k) is not int or not 1 <= top_k <= MAX_SEARCH_RESULTS:
        raise ValueError(f"top_k must be between 1 and {MAX_SEARCH_RESULTS}")
    if mode not in {"lexical", "hybrid"}:
        raise ValueError("Unknown experimental search mode")
    if mode == "hybrid" and query_embedding is None:
        raise ValueError("Hybrid search requires a query embedding")
    if filters is not None:
        validate_search_filters(filters)

    lexical = await retrieve_lexical_candidates(db, query, lexical_k, REVIEW_FLOOR)
    semantic = (
        await search_games_by_embedding(client, query_embedding, candidate_k)
        if mode == "hybrid" and query_embedding is not None
        else []
    )

    # Dict insertion order preserves retrieval order; duplicate IDs cannot acquire
    # multiple ranks in either channel or consume more than one result slot.
    ids_to_name = {
        row["steam_app_id"]: row["name"] for row in [*semantic, *lexical.candidates]
    }
    retrieved_ids = frozenset(ids_to_name)
    metadata = await get_candidate_ranking_metadata(db, list(ids_to_name))

    def eligible_source(source: list[SimilarGame]) -> list[int]:
        eligible = filter_eligible_candidates(
            source, metadata, min_total_reviews=REVIEW_FLOOR
        )
        return list(
            dict.fromkeys(
                row["steam_app_id"]
                for row in eligible
                if filters is None
                or matches_search_filters(metadata[row["steam_app_id"]], filters)
            )
        )

    lexical_ids = eligible_source(lexical.candidates)
    semantic_ids = eligible_source(semantic)
    eligible_ids = frozenset(lexical_ids) | frozenset(semantic_ids)
    exact_title_ids = lexical.exact_title_ids & eligible_ids
    ranked = []
    if eligible_ids:
        max_reviews = await get_total_max_reviews(db)
        popularity = calculate_popularity_scores(
            {app_id: metadata[app_id] for app_id in eligible_ids}, max_reviews
        )
        semantic_scores: dict[int, float] = {}
        for row in semantic:
            semantic_scores.setdefault(row["steam_app_id"], row["score"])
        relevance = (
            reciprocal_rank_fusion(lexical_ids, semantic_ids)
            if mode == "hybrid"
            else {
                app_id: (RRF_CONSTANT + 1) / (RRF_CONSTANT + rank)
                for rank, app_id in enumerate(lexical_ids, 1)
            }
        )
        for app_id in relevance:
            item = metadata[app_id]
            quality = calculate_review_quality(
                item.total_positive, item.total_negative, item.total_reviews
            )
            # Lexical-only ranks isolate the lexical ordering from popularity and
            # reviews. The hybrid mode applies the existing search weights.
            score = relevance[app_id]
            if mode == "hybrid":
                score = 0.70 * score + 0.15 * popularity[app_id] + 0.15 * quality
            if app_id in exact_title_ids:
                score = 1.0
            ranked.append(
                RankedSearchGame(
                    steam_app_id=app_id,
                    name=ids_to_name[app_id],
                    similarity_score=semantic_scores.get(app_id, 0.0),
                    popularity_score=popularity[app_id],
                    review_quality=quality,
                    hybrid_score=score,
                )
            )
        ranked.sort(
            key=lambda game: (
                game.steam_app_id not in exact_title_ids,
                -game.hybrid_score,
                game.steam_app_id,
            )
        )
    return ExperimentalSearchResult(
        ranked=ranked[:top_k],
        lexical_candidates=lexical.candidates,
        semantic_candidates=semantic,
        lexical_eligible_ids=frozenset(lexical_ids),
        semantic_eligible_ids=frozenset(semantic_ids),
        eligible_ids=eligible_ids,
        retrieved_ids=retrieved_ids,
        exact_title_ids=exact_title_ids,
    )
