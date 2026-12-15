"""Search-specific ranking of a single Qdrant candidate pool."""

from dataclasses import dataclass
from math import isfinite

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Document
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.services.discover_tags import (
    DiscoverTagIntent,
    supplemental_review_quality,
    supports_cooperative_play,
    tag_candidates,
    with_catalogue_supplement,
)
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


@dataclass(frozen=True)
class RankedSearchGame:
    steam_app_id: int
    name: str
    similarity_score: float
    popularity_score: float
    review_quality: float
    hybrid_score: float
    matched_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class HybridSearchResult:
    raw_candidates: list[SimilarGame]
    eligible_count: int
    eligible_ids: frozenset[int]
    missing_metadata_ids: frozenset[int]
    ranked: list[RankedSearchGame]
    structured_count: int = 0

    @property
    def retrieved_count(self) -> int:
        return len(self.raw_candidates)

    @property
    def metadata_count(self) -> int:
        return self.retrieved_count - len(self.missing_metadata_ids)

    @property
    def returned_count(self) -> int:
        return len(self.ranked)


async def hybrid_search_games(
    db: AsyncSession,
    client: AsyncQdrantClient,
    query_embedding: list[float] | Document,
    *,
    candidate_k: int = 1000,
    top_k: int = 20,
    min_total_reviews: int = 100,
    similarity_weight: float = 0.70,
    popularity_weight: float = 0.15,
    review_quality_weight: float = 0.15,
    filters: SearchFilters | None = None,
    tag_intent: DiscoverTagIntent | None = None,
    prefer_review_quality: bool = False,
    descriptive_query: str | None = None,
) -> HybridSearchResult:
    """Merge Discover evidence, then filter and rank eligible catalogue games."""
    if type(candidate_k) is not int or not 1 <= candidate_k <= MAX_SEARCH_RESULTS:
        raise ValueError(f"candidate_k must be between 1 and {MAX_SEARCH_RESULTS}")
    if type(top_k) is not int or not 1 <= top_k <= MAX_SEARCH_RESULTS:
        raise ValueError(f"top_k must be between 1 and {MAX_SEARCH_RESULTS}")
    if type(min_total_reviews) is not int or min_total_reviews < 0:
        raise ValueError("min_total_reviews must be a non-negative integer")
    weights = (similarity_weight, popularity_weight, review_quality_weight)
    if any(not isfinite(weight) or weight < 0 for weight in weights):
        raise ValueError("Search weights must be finite and non-negative")
    if abs(sum(weights) - 1.0) > 1e-9:
        raise ValueError("Search weights must sum to 1")
    if filters is not None:
        validate_search_filters(filters)

    candidates = await search_games_by_embedding(client, query_embedding, candidate_k)
    review_blend = 1.0 if prefer_review_quality else 0.0
    if descriptive_query and not prefer_review_quality:
        title = descriptive_query.casefold()
        # Preserve an exact title already present in the vector results. The
        # API separately guards queries whose text would otherwise be rewritten.
        if not any(
            candidate["name"].strip().casefold() == title for candidate in candidates
        ):
            review_blend = 0.5
    verified = tag_candidates(tag_intent) if tag_intent and tag_intent.tags else {}
    if verified:
        seen_ids = {candidate["steam_app_id"] for candidate in candidates}
        candidates = candidates + [
            {"steam_app_id": app_id, "score": 0.0, "name": match.name}
            for app_id, match in verified.items()
            if app_id not in seen_ids
        ]
    if not candidates:
        return HybridSearchResult([], 0, frozenset(), frozenset(), [])

    metadata = await get_candidate_ranking_metadata(
        db, [candidate["steam_app_id"] for candidate in candidates]
    )
    for app_id in verified.keys() & metadata.keys():
        metadata[app_id] = with_catalogue_supplement(metadata[app_id])
    missing_metadata_ids = frozenset(
        candidate["steam_app_id"]
        for candidate in candidates
        if candidate["steam_app_id"] not in metadata
    )
    eligible = filter_eligible_candidates(
        candidates, metadata, min_total_reviews=min_total_reviews
    )
    eligible_ids = frozenset(candidate["steam_app_id"] for candidate in eligible)
    if not eligible:
        return HybridSearchResult(candidates, 0, eligible_ids, missing_metadata_ids, [])

    structured = [
        candidate
        for candidate in eligible
        if filters is None
        or matches_search_filters(metadata[candidate["steam_app_id"]], filters)
    ]
    if not structured:
        return HybridSearchResult(
            candidates, len(eligible), eligible_ids, missing_metadata_ids, [], 0
        )

    structured_ids = {candidate["steam_app_id"] for candidate in structured}
    structured_metadata = {app_id: metadata[app_id] for app_id in structured_ids}
    max_reviews = await get_total_max_reviews(db)
    popularity_scores = calculate_popularity_scores(structured_metadata, max_reviews)
    has_tag_matches = not structured_ids.isdisjoint(verified)
    cooperative_ids = set()
    if prefer_review_quality and tag_intent and tag_intent.cooperative:
        cooperative_ids = {
            app_id
            for app_id, item in structured_metadata.items()
            if supports_cooperative_play(item)
        }
    ranked = []
    for candidate in structured:
        app_id = candidate["steam_app_id"]
        item = metadata[app_id]
        popularity = popularity_scores[app_id]
        quality = calculate_review_quality(
            item.total_positive, item.total_negative, item.total_reviews
        )
        match = verified.get(app_id)
        if match:
            store_quality = supplemental_review_quality(item)
            if store_quality is not None:
                quality = store_quality
        similarity = candidate["score"]
        # Review volume has diminishing returns, and mixed reception dampens its effect.
        review_signal = (
            quality * (0.4 + 0.6 * quality) * (0.35 + 0.65 * min(1.0, popularity))
        )
        score = similarity_weight * similarity
        score = score + popularity_weight * popularity + review_quality_weight * quality
        if review_blend:
            score += review_blend * (
                (popularity_weight + review_quality_weight) * review_signal
                - popularity_weight * popularity
                - review_quality_weight * quality
            )
        matched_tags = match.tags if match else ()
        if tag_intent and tag_intent.combines_world_features:
            support = tag_intent.support(item)
            matched_tags += tuple(
                label for label in support if label not in matched_tags
            )
            requested_facets = len(tag_intent.tags) + tag_intent.context_count
            coverage = len(matched_tags) / requested_facets
            prominence = match.primary_count / requested_facets if match else 0.0
            reputation = 0.5 * (min(1.0, popularity) + quality)
            reputation += review_blend * (review_signal - reputation)
            # Description similarity still contributes for candidates with sparse tags.
            score = (
                0.61 * coverage
                + 0.28 * max(0.0, similarity)
                + 0.03 * prominence
                + 0.08 * reputation
            )
        elif tag_intent and has_tag_matches:
            if match:
                support = tag_intent.support(item)
                requested_facets = tag_intent.context_count
                relevance = (len(match.tags) + len(support)) / (
                    len(tag_intent.tags) + requested_facets
                )
                # Keep verified candidates competitive even without a vector hit.
                semantic = 0.30 if requested_facets else 0.10
                tag_reputation = (0.78 - semantic) * min(
                    1.0, popularity
                ) + 0.22 * quality
                if review_blend:
                    tag_reputation += review_blend * (
                        (1.0 - semantic) * review_signal - tag_reputation
                    )
                primary_weight = 0.02 if requested_facets else 0.06
                score = (
                    0.18
                    + 0.52 * relevance
                    + primary_weight * match.primary_count / len(match.tags)
                    + (0.30 - primary_weight) * (tag_reputation + semantic * similarity)
                )
            else:
                score *= 0.18
        if cooperative_ids:
            # Keep an explicit co-op match ahead of review-only evidence.
            score = 0.5 * score + (0.5 if app_id in cooperative_ids else 0.0)
        ranked.append(
            RankedSearchGame(
                steam_app_id=app_id,
                name=candidate["name"],
                similarity_score=similarity,
                popularity_score=popularity,
                review_quality=quality,
                hybrid_score=score,
                matched_tags=matched_tags,
            )
        )

    ranked.sort(
        key=lambda game: (-game.hybrid_score, -game.similarity_score, game.steam_app_id)
    )
    return HybridSearchResult(
        candidates,
        len(eligible),
        eligible_ids,
        missing_metadata_ids,
        ranked[:top_k],
        len(structured),
    )
