"""Inspect live vector retrieval, eligibility and rankings for eight public searches."""

import argparse
import asyncio
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from math import isclose, isfinite
from pathlib import Path
from time import perf_counter

from qdrant_client import AsyncQdrantClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.ml.game_text import build_game_embedding_text
from gamerec.ml.similarity import cosine_similarity
from gamerec.models.game import Game
from gamerec.models.game_embedding import GameEmbedding
from gamerec.services.hybrid_search import hybrid_search_games
from gamerec.services.query_embedding_client import get_query_embedding
from gamerec.services.search_filters import SearchFilters

FPS_GAMES = (
    ("Counter-Strike 2", 730),
    ("DOOM Eternal", 782330),
    ("Apex Legends", 1172470),
)
EXAMPLES = (
    ("fps", FPS_GAMES),
    ("first person shooter", FPS_GAMES),
    ("competitive fps", (FPS_GAMES[0], FPS_GAMES[2], ("Rainbow Six Siege", 359550))),
    (
        "single player fps story",
        (FPS_GAMES[1], ("Titanfall 2", 1237970), ("Half-Life 2", 220)),
    ),
    (
        "soulslike",
        (("ELDEN RING", 1245620), ("DARK SOULS III", 374320), ("Lies of P", 1627720)),
    ),
    (
        "rpg",
        (
            ("Baldur's Gate 3", 1086940),
            ("Skyrim Special Edition", 489830),
            ("Cyberpunk 2077", 1091500),
        ),
    ),
    (
        "open world survival crafting",
        (("Valheim", 892970), ("Grounded", 962130), ("Subnautica", 264710)),
    ),
    (
        "turn based rpg",
        (
            ("Baldur's Gate 3", 1086940),
            ("Divinity: Original Sin 2", 435150),
            ("Persona 5 Royal", 1687950),
        ),
    ),
)


async def inspect_fps_games(db: AsyncSession, client: AsyncQdrantClient) -> list[dict]:
    ids = [app_id for _, app_id in FPS_GAMES]
    games = {
        game.steam_app_id: game
        for game in (
            await db.scalars(select(Game).where(Game.steam_app_id.in_(ids)))
        ).all()
    }
    embeddings = {
        row.steam_app_id: row
        for row in (
            await db.scalars(
                select(GameEmbedding).where(
                    GameEmbedding.steam_app_id.in_(ids),
                    GameEmbedding.model_name == settings.embeddings_model_name,
                    GameEmbedding.model_revision == settings.embeddings_model_revision,
                )
            )
        ).all()
    }
    points = {
        int(point.id): point
        for point in await client.retrieve(
            collection_name=settings.qdrant_game_collection,
            ids=ids,
            with_payload=True,
            with_vectors=True,
        )
    }

    results = []
    for name, app_id in FPS_GAMES:
        game = games.get(app_id)
        embedding = embeddings.get(app_id)
        point = points.get(app_id)
        reconstructed = build_game_embedding_text(game) if game is not None else None
        reconstructed_hash = (
            hashlib.sha256(reconstructed.encode("utf-8")).hexdigest()
            if reconstructed is not None
            else None
        )
        sql_hash = embedding.input_hash if embedding is not None else None
        qdrant_payload = (point.payload or {}) if point is not None else {}
        qdrant_hash = qdrant_payload.get("input_hash")
        qdrant_vector = point.vector if point is not None else None
        sql_vector = embedding.embedding if embedding is not None else None
        vectors_match = None
        if isinstance(qdrant_vector, list) and sql_vector is not None:
            vectors_match = len(qdrant_vector) == len(sql_vector) and all(
                isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
                for a, b in zip(qdrant_vector, sql_vector, strict=True)
            )
        results.append(
            {
                "steam_app_id": app_id,
                "name": game.name if game is not None else name,
                "postgres_game_exists": game is not None,
                "postgres_current_embedding_exists": embedding is not None,
                "qdrant_point_exists": point is not None,
                "metadata": (
                    {
                        "short_description": game.short_description,
                        "genres": game.genres,
                        "categories": game.categories,
                        "developers": game.developers,
                        "publishers": game.publishers,
                        "release_date": game.release_date.isoformat()
                        if game.release_date
                        else None,
                        "metadata_available": game.metadata_available,
                        "total_reviews": game.total_reviews,
                        "review_score_desc": game.review_score_desc,
                    }
                    if game is not None
                    else None
                ),
                "reconstructed_embedding_text": reconstructed,
                "reconstructed_text_matches_postgres_hash": (
                    reconstructed_hash == sql_hash
                    if reconstructed_hash is not None and sql_hash is not None
                    else None
                ),
                "qdrant_payload_hash_matches_postgres_hash": (
                    qdrant_hash == sql_hash
                    if qdrant_hash is not None and sql_hash is not None
                    else None
                ),
                "qdrant_vector_matches_postgres_vector": vectors_match,
                "qdrant_payload": qdrant_payload,
            }
        )
    return results


async def diagnose_query(
    db: AsyncSession,
    client: AsyncQdrantClient,
    query: str,
    expected: tuple[tuple[str, int], ...],
    variant: str,
) -> dict:
    started = perf_counter()
    processed = query.strip()
    if variant == "expanded":
        from gamerec.services.search_query import prepare_search_query

        processed = await prepare_search_query(db, processed)
    embedding = await get_query_embedding(processed)
    # Request the full ranked pool so diagnostics can identify positions below the
    # API's default top 20. Candidate limit, eligibility and ranking are unchanged.
    result = await hybrid_search_games(
        db, client, embedding, candidate_k=1000, top_k=1000, filters=SearchFilters()
    )
    elapsed_ms = (perf_counter() - started) * 1000
    raw_ranks = {
        row["steam_app_id"]: (rank, row["score"])
        for rank, row in enumerate(result.raw_candidates, start=1)
    }
    final_ranks = {
        row.steam_app_id: (rank, row.hybrid_score)
        for rank, row in enumerate(result.ranked, start=1)
    }
    indexed = {
        int(point.id): point.vector
        for point in await client.retrieve(
            collection_name=settings.qdrant_game_collection,
            ids=[app_id for _, app_id in expected],
            with_payload=False,
            with_vectors=True,
        )
    }
    diagnostics = []
    for name, app_id in expected:
        raw_rank, similarity = raw_ranks.get(app_id, (None, None))
        final_rank, final_score = final_ranks.get(app_id, (None, None))
        point_vector = indexed.get(app_id)
        direct_cosine = None
        if (
            isinstance(point_vector, list)
            and len(point_vector) == len(embedding)
            and all(isfinite(value) for value in point_vector)
            and any(point_vector)
        ):
            direct_cosine = cosine_similarity(embedding, point_vector)
        if app_id not in indexed:
            status = "not indexed"
        elif raw_rank is None:
            status = "not retrieved"
        elif app_id in result.missing_metadata_ids:
            status = "missing PostgreSQL metadata"
        elif app_id not in result.eligible_ids:
            status = "filtered by minimum reviews"
        elif final_rank is None:
            status = "filtered by structured conditions"
        elif final_rank > 20:
            status = "ranked below top 20"
        else:
            status = "returned in top 20"
        diagnostics.append(
            {
                "steam_app_id": app_id,
                "name": name,
                "indexed": app_id in indexed,
                "raw_rank": raw_rank,
                "similarity_score": similarity,
                "direct_indexed_cosine": direct_cosine,
                "eligible": app_id in result.eligible_ids,
                "final_rank": final_rank,
                "hybrid_score": final_score,
                "status": status,
            }
        )
    return {
        "query": query,
        "embedding_query": processed,
        "latency_ms": elapsed_ms,
        "retrieved_count": result.retrieved_count,
        "retrieval_cutoff_score": (
            result.raw_candidates[-1]["score"]
            if len(result.raw_candidates) == 1000
            else None
        ),
        "metadata_count": result.metadata_count,
        "eligible_count": result.eligible_count,
        "structured_count": result.structured_count,
        "expected_games": diagnostics,
        "raw_candidates": result.raw_candidates,
        "eligible_steam_app_ids": sorted(result.eligible_ids),
        "final_ranking": [asdict(row) for row in result.ranked],
    }


async def main(variant: str) -> None:
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            metadata = await inspect_fps_games(db, client)
            queries = [
                await diagnose_query(db, client, query, expected, variant)
                for query, expected in EXAMPLES
            ]
        now = datetime.now(UTC)
        artifact = {
            "variant": variant,
            "created_at": now.isoformat(),
            "settings": {
                "model_name": settings.embeddings_model_name,
                "model_revision": settings.embeddings_model_revision,
                "collection": settings.qdrant_game_collection,
                "candidate_limit": 1000,
                "api_return_limit": 20,
                "minimum_reviews": 100,
                "similarity_weight": 0.7,
                "popularity_weight": 0.15,
                "review_quality_weight": 0.15,
            },
            "embedding_text_note": "Reconstructed from current catalogue metadata; no historical input text was loaded.",
            "fps_game_metadata": metadata,
            "queries": queries,
        }
        output = Path("benchmark_results/search")
        output.mkdir(parents=True, exist_ok=True)
        path = output / f"diagnose_quality_{variant}_{now:%Y%m%dT%H%M%S%fZ}.json"
        path.write_text(
            json.dumps(artifact, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        print(path)
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--variant", choices=("baseline", "expanded"), default="baseline"
    )
    asyncio.run(main(parser.parse_args().variant))
