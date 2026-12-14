"""Evaluation-only retrieval variants and candidate-funnel measurements."""

from dataclasses import dataclass
from datetime import date
from time import perf_counter

from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.scripts.evaluate_recommendation_quality import (
    milliseconds,
    retrieve_popular,
)
from gamerec.services.hybrid_user_recommendation import (
    filter_eligible_candidates,
    get_candidate_ranking_metadata,
)
from gamerec.services.personalised_recommendation import (
    MIN_TOTAL_REVIEWS,
    PROFILE_CANDIDATE_K,
    SEED_CANDIDATE_K,
    SEED_GAME_COUNT,
    rank_recommendation_candidates,
)
from gamerec.services.recommendation_quality import holdout_metrics
from gamerec.services.user_profile import UserGameProfile, construct_profile_vector
from gamerec.services.user_recommendation import (
    filter_owned_games,
    get_user_recommendation_candidates,
    merge_candidate_ids,
    score_candidates_to_profile,
    select_representative_seed_games,
)

CANDIDATE_CUTOFFS = (100, 250, 500)
TOP_K = 20


@dataclass(frozen=True)
class RetrievalConfig:
    profile_limit: int = PROFILE_CANDIDATE_K
    seed_limit: int = SEED_CANDIDATE_K
    seeds: int = SEED_GAME_COUNT
    popularity_limit: int = 0


@dataclass
class CandidatePool:
    profile: list[dict]
    seeds: list[dict]
    popular: list[dict]
    merged: list[dict]
    unowned: list[dict]
    scored: list[dict]
    timings: dict[str, float]


def app_ids(candidates: list[dict]) -> set[int]:
    return {item["steam_app_id"] for item in candidates}


async def retrieve_candidates(
    db: AsyncSession,
    client: AsyncQdrantClient,
    profile_vector: list[float],
    seed_games: list[UserGameProfile],
    owned: frozenset[int],
    config: RetrievalConfig,
) -> CandidatePool:
    start = perf_counter()
    profile = await get_user_recommendation_candidates(
        client, profile_vector, config.profile_limit
    )
    after_profile = perf_counter()
    seeds = []
    for seed in seed_games:
        seeds.extend(
            await get_user_recommendation_candidates(
                client, seed.vector, config.seed_limit
            )
        )
    after_seeds = perf_counter()
    popular = (
        [
            {"steam_app_id": app_id, "name": name}
            for app_id, name in await retrieve_popular(
                db, client, owned, limit=config.popularity_limit
            )
        ]
        if config.popularity_limit
        else []
    )
    after_popular = perf_counter()
    merged = merge_candidate_ids(profile, [*seeds, *popular])
    unowned = filter_owned_games(merged, set(owned))
    scored = await score_candidates_to_profile(db, unowned, profile_vector)
    end = perf_counter()
    return CandidatePool(
        profile,
        seeds,
        popular,
        merged,
        unowned,
        scored,
        {
            "qdrant_profile_ms": milliseconds(start, after_profile),
            "qdrant_seeds_ms": milliseconds(after_profile, after_seeds),
            "popularity_lookup_ms": milliseconds(after_seeds, after_popular),
            "vector_rescore_ms": milliseconds(after_popular, end),
            "retrieval_ms": milliseconds(start, end),
        },
    )


def recall_at_candidate_budgets(
    ordered_ids: list[int], targets: frozenset[int]
) -> dict[str, float]:
    return {
        str(k): len(targets.intersection(ordered_ids[:k])) / len(targets)
        for k in CANDIDATE_CUTOFFS
    }


def candidate_diagnostics(
    pool: CandidatePool,
    eligible_ids: set[int],
    top_ids: list[int],
    targets: frozenset[int],
    popular_head: set[int],
) -> dict:
    profile, seeds, popular = (
        app_ids(items) for items in (pool.profile, pool.seeds, pool.popular)
    )
    merged, unowned, scored = (
        app_ids(items) for items in (pool.merged, pool.unowned, pool.scored)
    )
    head = targets & popular_head
    tail = targets - popular_head
    return {
        "counts": {
            "profile_rows": len(pool.profile),
            "seed_rows": len(pool.seeds),
            "distinct_seeds": len(seeds),
            "profile_seed_overlap": len(profile & seeds),
            "popularity_rows": len(pool.popular),
            "popularity_unique_to_branch": len(popular - profile - seeds),
            "duplicates_removed": len(pool.profile)
            + len(pool.seeds)
            + len(pool.popular)
            - len(merged),
            "training_owned_removed": len(merged - unowned),
            "vector_removed": len(unowned - scored),
            "metadata_or_review_removed": len(scored - eligible_ids),
            "eligible_pool": len(eligible_ids),
        },
        "targets": {
            "total": len(targets),
            "profile_only_eligible": len((targets & profile & eligible_ids) - seeds),
            "seed_only_eligible": len((targets & seeds & eligible_ids) - profile),
            "both_vector_sources_eligible": len(
                targets & profile & seeds & eligible_ids
            ),
            "popularity_only_eligible": len(
                (targets & popular & eligible_ids) - profile - seeds
            ),
            "absent_from_raw_sources": len(targets - merged),
            "removed_as_owned": len(targets & (merged - unowned)),
            "removed_for_vector": len(targets & (unowned - scored)),
            "removed_for_metadata_or_reviews": len(targets & (scored - eligible_ids)),
            "eligible_below_top20": len((targets & eligible_ids) - set(top_ids)),
            "top20": len(targets.intersection(top_ids)),
            "popular_head_total": len(head),
            "popular_head_retrieved": len(head & eligible_ids),
            "other_total": len(tail),
            "other_retrieved": len(tail & eligible_ids),
        },
    }


async def run_variant(
    db, client, case, config, as_of: date, popular_head: set[int], *, content=False
):
    start = perf_counter()
    history, profiles = case.training["content" if content else "hybrid"]
    vector = construct_profile_vector(profiles)
    if vector is None:
        raise ValueError("Unusable evaluation profile")
    seeds = select_representative_seed_games(profiles, config.seeds)
    prepared = perf_counter()
    pool = await retrieve_candidates(
        db, client, vector, seeds, case.split.training_owned_ids, config
    )
    retrieved = perf_counter()

    async def load_affinity():
        return history

    if content:
        metadata = await get_candidate_ranking_metadata(db, list(app_ids(pool.scored)))
        eligible = filter_eligible_candidates(
            pool.scored, metadata, min_total_reviews=MIN_TOTAL_REVIEWS
        )
        eligible.sort(key=lambda item: (-item["score"], item["steam_app_id"]))
        ranked = [(item["steam_app_id"], item["name"]) for item in eligible[:TOP_K]]
        eligible_ids = app_ids(eligible)
    else:
        full_ranking = await rank_recommendation_candidates(
            db,
            pool.scored,
            load_affinity_metadata=load_affinity,
            as_of=as_of,
        )
        ranked = [(item.steam_app_id, item.name) for item in full_ranking[:TOP_K]]
        eligible_ids = {item.steam_app_id for item in full_ranking}

    end = perf_counter()
    targets = case.split.target_ids
    top_ids = [app_id for app_id, _ in ranked]
    if eligible_ids & case.split.training_owned_ids:
        raise ValueError("Training-owned game survived candidate filtering")
    # Compare equally sized eligible pools by their retrieval signal, before
    # production hybrid ranking. Supplement candidates use their profile cosine too.
    by_similarity = sorted(
        (item for item in pool.scored if item["steam_app_id"] in eligible_ids),
        key=lambda item: (-item["score"], item["steam_app_id"]),
    )
    return {
        "metrics": holdout_metrics(top_ids, targets),
        "coverage": len(eligible_ids & targets) / len(targets),
        "candidate_recall": recall_at_candidate_budgets(
            [item["steam_app_id"] for item in by_similarity], targets
        ),
        "funnel": candidate_diagnostics(
            pool, eligible_ids, top_ids, targets, popular_head
        ),
        "timings": {
            "preparation_ms": milliseconds(start, prepared),
            **pool.timings,
            "scoring_ms": milliseconds(retrieved, end),
            "total_ms": milliseconds(start, end),
        },
        "top": ranked,
    }, app_ids(pool.profile)
