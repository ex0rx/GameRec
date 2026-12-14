"""Compare local numeric and Qdrant-hosted inference against one cloud index."""

import asyncio

import httpx
from qdrant_client.http.exceptions import ApiException
from qdrant_client.models import Document
from sqlalchemy.exc import SQLAlchemyError

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.services.query_embedding_client import (
    EmbeddingServiceUnavailable,
    get_query_embedding,
)
from gamerec.services.search_query import prepare_search_query
from gamerec.services.semantic_search import search_games_by_embedding

QUERIES = (
    "Baldur's Gate 3",
    "Cyberpunk 2077",
    "soulslike",
    "cooperative survival game with crafting",
    "open world RPG with character progression",
    "turn-based strategy with city building",
    "story-rich single-player mystery",
    "fast-paced first-person shooter",
)


async def verify() -> bool:
    if settings.query_embedding_provider != "qdrant":
        raise SystemExit("Set QUERY_EMBEDDING_PROVIDER=qdrant for this check")
    client = get_qdrant_client()
    all_passed = True
    try:
        for query in QUERIES:
            async with SessionLocal() as db:
                prepared = await prepare_search_query(db, query)
            numeric = await get_query_embedding(prepared)
            local = await search_games_by_embedding(client, numeric, 20)
            hosted = await search_games_by_embedding(
                client,
                Document(text=prepared, model="sentence-transformers/all-minilm-l6-v2"),
                20,
            )
            local_scores = {row["steam_app_id"]: row["score"] for row in local}
            hosted_scores = {row["steam_app_id"]: row["score"] for row in hosted}
            common = local_scores.keys() & hosted_scores.keys()
            delta = max(
                (
                    abs(local_scores[app_id] - hosted_scores[app_id])
                    for app_id in common
                ),
                default=float("inf"),
            )
            passed = (
                len(common) >= 19
                and local[0]["steam_app_id"] == hosted[0]["steam_app_id"]
                and delta <= 0.003
            )
            all_passed &= passed
            print(
                f"{query}: overlap={len(common)}/20, max score delta={delta:.6f}, pass={passed}"
            )
    finally:
        await client.close()
        await engine.dispose()
    return all_passed


if __name__ == "__main__":
    try:
        passed = asyncio.run(verify())
    except (
        ApiException,
        EmbeddingServiceUnavailable,
        httpx.HTTPError,
        SQLAlchemyError,
        OSError,
        ValueError,
    ) as exc:
        raise SystemExit(f"Inference check failed ({type(exc).__name__})") from None
    raise SystemExit(0 if passed else 1)
