"""Benchmark-only retrieval routed by literal title or verified catalogue labels."""

import re
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from qdrant_client import AsyncQdrantClient
from sqlalchemy import Select, case, func, literal_column, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game, game_search_non_title_document
from gamerec.services.experimental_search import REVIEW_FLOOR, lexical_query_text
from gamerec.services.hybrid_search import RankedSearchGame
from gamerec.services.hybrid_user_recommendation import (
    CandidateRankingMetadata,
    calculate_popularity_scores,
    calculate_review_quality,
    get_candidate_ranking_metadata,
    get_total_max_reviews,
)
from gamerec.services.query_embedding_client import get_query_embedding
from gamerec.services.search_filters import SearchFilters, matches_search_filters
from gamerec.services.search_query import prepare_search_query
from gamerec.services.semantic_search import (
    MAX_SEARCH_RESULTS,
    search_games_by_embedding,
)
from gamerec.services.title_suggestions import eligible_title_query
from gamerec.services.vector_store import SimilarGame

Route = Literal["title", "metadata", "descriptive"]
SQL_CANDIDATE_K = 200
TITLE_K = 20
_LEXICAL_K = 40
_NON_ALNUM = re.compile(r"[\W_]+")
_NEGATION = {"no", "not", "without", "avoid", "exclude", "except"}


@dataclass(frozen=True)
class LabelMatch:
    field: Literal["genres", "categories"]
    labels: tuple[str, ...]


_RPG = LabelMatch("genres", ("RPG",))
_COOP = LabelMatch(
    "categories", ("Co-op", "Online Co-op", "LAN Co-op", "Shared/Split Screen Co-op")
)
_MULTIPLAYER = LabelMatch("categories", ("Multi-player", "Cross-Platform Multiplayer"))
LABELS = {
    "rpg": _RPG,
    "role playing game": _RPG,
    "role playing games": _RPG,
    "strategy": LabelMatch("genres", ("Strategy",)),
    "simulation": LabelMatch("genres", ("Simulation",)),
    "co op": _COOP,
    "coop": _COOP,
    "cooperative": _COOP,
    "co operative": _COOP,
    "multiplayer": _MULTIPLAYER,
    "multi player": _MULTIPLAYER,
}


@dataclass(frozen=True)
class SearchIntent:
    standalone: LabelMatch | None
    hints: tuple[LabelMatch, ...]


@dataclass(frozen=True)
class QueryAwareSearchResult:
    ranked: list[RankedSearchGame]
    title_candidates: list[SimilarGame]
    metadata_candidates: list[SimilarGame]
    semantic_candidates: list[SimilarGame]
    lexical_candidates: list[SimilarGame]
    eligible_ids: frozenset[int]
    route: Route
    processed_query: str | None
    timings: dict[str, float]


def canonical_words(text: str) -> str:
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def interpret_query(query: str) -> SearchIntent:
    # Preserve quoted expressions as title/semantic terms, without deriving labels.
    if any(quote in query for quote in ('"', "“", "”")):
        return SearchIntent(None, ())
    canonical = canonical_words(query)
    standalone = LABELS.get(canonical)
    words = canonical.split()
    # Negation has scope we cannot recover reliably with this small vocabulary.
    if _NEGATION.intersection(words):
        return SearchIntent(None, ())
    hints = tuple(
        dict.fromkeys(
            label for term, label in LABELS.items() if f" {term} " in f" {canonical} "
        )
    )
    return SearchIntent(standalone, hints)


def exact_title_statement(query: str, floor: int) -> Select:
    """Use an indexed token pattern before verifying an exact normalized title."""
    canonical = canonical_words(query)
    title = func.lower(Game.name)
    normalized = func.btrim(func.regexp_replace(title, "[^[:alnum:]]+", " ", "g"))
    pattern = "%" + "%".join(canonical.split()) + "%"
    return (
        select(Game.steam_app_id, Game.name)
        .where(
            title.like(pattern),
            normalized == canonical,
            Game.total_reviews >= floor,
        )
        .order_by(
            case((title == query.lower(), 0), else_=1),
            Game.total_reviews.desc(),
            Game.steam_app_id,
        )
        .limit(TITLE_K)
    )


def metadata_statement(match: LabelMatch, floor: int) -> Select:
    values = Game.genres if match.field == "genres" else Game.categories
    return (
        select(Game.steam_app_id, Game.name)
        .where(
            Game.total_reviews >= floor,
            func.jsonb_typeof(values) == "array",
            values.has_any(array(list(match.labels))),
        )
        .order_by(Game.total_reviews.desc(), Game.steam_app_id)
        .limit(SQL_CANDIDATE_K)
    )


async def read_catalogue_candidates(
    db: AsyncSession, statement: Select
) -> list[SimilarGame]:
    return [
        {"steam_app_id": row.steam_app_id, "name": row.name, "score": 0.0}
        for row in (await db.execute(statement)).all()
    ]


def _quoted_title(query: str) -> str:
    if (query.startswith('"') and query.endswith('"')) or (
        query.startswith("“") and query.endswith("”")
    ):
        return query[1:-1].strip()
    return query


async def bounded_lexical_evidence(
    db: AsyncSession, query: str, app_ids: set[int]
) -> list[SimilarGame]:
    """Match the Phase B non-title document over the eligible semantic pool only."""
    if not app_ids:
        return []
    document = game_search_non_title_document()
    terms = func.plainto_tsquery(
        literal_column("'english'::regconfig"), lexical_query_text(query)
    )
    rank = func.ts_rank_cd(document, terms).label("score")
    stmt = (
        select(Game.steam_app_id, Game.name, rank)
        .where(Game.steam_app_id.in_(sorted(app_ids)), document.bool_op("@@")(terms))
        .order_by(rank.desc(), Game.steam_app_id)
        .limit(_LEXICAL_K)
    )
    return [
        {"steam_app_id": row.steam_app_id, "name": row.name, "score": float(row.score)}
        for row in (await db.execute(stmt)).all()
    ]


def label_matches(metadata: CandidateRankingMetadata, match: LabelMatch) -> bool:
    values = getattr(metadata, match.field)
    return isinstance(values, list) and bool(
        {value.strip().casefold() for value in values if isinstance(value, str)}
        & {value.casefold() for value in match.labels}
    )


def eligible_metadata(
    metadata: dict[int, CandidateRankingMetadata], floor: int, filters: SearchFilters
) -> dict[int, CandidateRankingMetadata]:
    return {
        app_id: item
        for app_id, item in metadata.items()
        if (item.total_reviews or 0) >= floor and matches_search_filters(item, filters)
    }


def rank_query_aware(
    *,
    title: list[SimilarGame],
    structured: list[SimilarGame],
    semantic: list[SimilarGame],
    lexical: list[SimilarGame],
    metadata: dict[int, CandidateRankingMetadata],
    max_reviews: int,
    hints: tuple[LabelMatch, ...],
    route: Route,
) -> list[RankedSearchGame]:
    title_tier = {
        row["steam_app_id"]: i
        for i, row in enumerate(title)
        if row["steam_app_id"] in metadata
    }
    verified_metadata = {row["steam_app_id"] for row in structured}
    lexical_support = {row["steam_app_id"] for row in lexical}
    semantic_scores = {row["steam_app_id"]: row["score"] for row in semantic}
    names = {
        row["steam_app_id"]: row["name"]
        for candidates in (semantic, structured, title)
        for row in candidates
    }
    popularity = calculate_popularity_scores(metadata, max_reviews)
    ranked = []
    for app_id, item in metadata.items():
        pop = popularity[app_id]
        review = calculate_review_quality(
            item.total_positive, item.total_negative, item.total_reviews
        )
        similarity = semantic_scores.get(app_id, 0.0)
        if app_id in title_tier:
            score = 1.0
        elif route == "metadata" and app_id in verified_metadata:
            score = 0.70 + 0.15 * pop + 0.15 * review
        else:
            score = 0.70 * similarity + 0.15 * pop + 0.15 * review
            if route == "descriptive" and hints:
                score += (
                    0.025
                    * sum(label_matches(item, hint) for hint in hints)
                    / len(hints)
                )
                if app_id in lexical_support:
                    score += 0.01
        ranked.append(
            RankedSearchGame(
                steam_app_id=app_id,
                name=names[app_id],
                similarity_score=similarity,
                popularity_score=pop,
                review_quality=review,
                hybrid_score=min(score, 1.0),
            )
        )
    ranked.sort(
        key=lambda row: (
            row.steam_app_id not in title_tier,
            title_tier.get(row.steam_app_id, TITLE_K),
            -row.hybrid_score,
            -row.similarity_score,
            row.steam_app_id,
        )
    )
    return ranked


async def query_aware_search_games(
    db: AsyncSession,
    client: AsyncQdrantClient,
    query: str,
    *,
    top_k: int = 20,
    filters: SearchFilters | None = None,
) -> QueryAwareSearchResult:
    """Run the smallest evidence path appropriate for the submitted query."""
    if type(top_k) is not int or not 1 <= top_k <= 100:
        raise ValueError("top_k must be between 1 and 100")
    clean = query.strip()
    if not clean:
        raise ValueError("Query cannot be blank.")
    filters = filters or SearchFilters()
    floor = max(REVIEW_FLOOR, filters.min_reviews or 0)

    start = perf_counter()
    intent = interpret_query(clean)
    title_query = _quoted_title(clean)
    timings = {"query_ms": (perf_counter() - start) * 1000}
    phase_start = perf_counter()
    titles = (
        await read_catalogue_candidates(db, exact_title_statement(title_query, floor))
        if len(title_query) <= 500 and eligible_title_query(title_query)
        else []
    )
    timings["title_ms"] = (perf_counter() - phase_start) * 1000

    def app_ids(candidates: list[SimilarGame]) -> list[int]:
        return [row["steam_app_id"] for row in candidates]

    phase_start = perf_counter()
    known = await get_candidate_ranking_metadata(db, app_ids(titles)) if titles else {}
    eligible_title = eligible_metadata(known, floor, filters)
    structured: list[SimilarGame] = []
    if intent.standalone and not eligible_title:
        structured = await read_catalogue_candidates(
            db, metadata_statement(intent.standalone, floor)
        )
        if structured:
            known.update(await get_candidate_ranking_metadata(db, app_ids(structured)))
    eligible = eligible_metadata(known, floor, filters)
    eligible_structured = set(eligible).intersection(app_ids(structured))
    route: Route = (
        "title"
        if eligible_title
        else "metadata"
        if eligible_structured
        else "descriptive"
    )
    timings["metadata_ms"] = (perf_counter() - phase_start) * 1000

    semantic: list[SimilarGame] = []
    processed: str | None = None
    timings.update(embedding_ms=0.0, semantic_ms=0.0, lexical_ms=0.0)
    if route != "metadata" or len(eligible_structured) < top_k:
        phase_start = perf_counter()
        processed = await prepare_search_query(db, clean)
        timings["query_ms"] += (perf_counter() - phase_start) * 1000
        phase_start = perf_counter()
        vector = await get_query_embedding(processed)
        timings["embedding_ms"] = (perf_counter() - phase_start) * 1000
        phase_start = perf_counter()
        semantic = await search_games_by_embedding(client, vector, MAX_SEARCH_RESULTS)
        timings["semantic_ms"] = (perf_counter() - phase_start) * 1000
        phase_start = perf_counter()
        unseen = set(app_ids(semantic)) - known.keys()
        if unseen:
            known.update(await get_candidate_ranking_metadata(db, sorted(unseen)))
        eligible = eligible_metadata(known, floor, filters)
        timings["metadata_ms"] += (perf_counter() - phase_start) * 1000

    lexical: list[SimilarGame] = []
    if route == "descriptive" and intent.hints:
        phase_start = perf_counter()
        lexical = await bounded_lexical_evidence(db, clean, set(eligible))
        timings["lexical_ms"] = (perf_counter() - phase_start) * 1000
    phase_start = perf_counter()
    ranked = rank_query_aware(
        title=titles,
        structured=structured,
        semantic=semantic,
        lexical=lexical,
        metadata=eligible,
        max_reviews=await get_total_max_reviews(db) if eligible else 0,
        hints=intent.hints,
        route=route,
    )
    timings["ranking_ms"] = (perf_counter() - phase_start) * 1000
    timings["total_ms"] = (perf_counter() - start) * 1000
    timings["retrieval_ranking_ms"] = (
        timings["total_ms"] - timings["query_ms"] - timings["embedding_ms"]
    )
    return QueryAwareSearchResult(
        ranked=ranked[:top_k],
        title_candidates=titles,
        metadata_candidates=structured,
        semantic_candidates=semantic,
        lexical_candidates=lexical,
        eligible_ids=frozenset(eligible),
        route=route,
        processed_query=processed,
        timings=timings,
    )
