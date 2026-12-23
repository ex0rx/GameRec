import hashlib
from datetime import UTC, date, datetime
from io import BytesIO

import httpx
import pytest
from qdrant_client import AsyncQdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException
from sqlalchemy import select, text

from gamerec.core.config import settings
from gamerec.ml.game_text import build_game_embedding_text
from gamerec.models import Game, GameEmbedding
from gamerec.scripts import hosted_catalogue as catalogue


def game_pair(app_id: int, name: str = "A catalogue game") -> dict:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    game = Game(
        steam_app_id=app_id,
        name=name,
        short_description="A testing adventure",
        is_free=False,
        release_date=date(2024, 6, 1),
        created_at=now,
        updated_at=now,
        genres=["Adventure"],
        metadata_available=True,
        metadata_synced_at=now,
    )
    embedding = GameEmbedding(
        steam_app_id=app_id,
        model_name=settings.embeddings_model_name,
        model_revision=settings.embeddings_model_revision,
        input_hash=hashlib.sha256(build_game_embedding_text(game).encode()).hexdigest(),
        embedding=[1.0] + [0.0] * 383,
        created_at=now,
    )
    return {
        "game": catalogue.values(game, catalogue.GAME_COLUMNS),
        "game_embedding": catalogue.values(embedding, catalogue.EMBEDDING_COLUMNS),
    }


def bundle(*pairs: dict) -> bytes:
    body = catalogue.encode(catalogue.header()) + b"".join(
        catalogue.encode(pair) for pair in pairs
    )
    return body + catalogue.encode(
        {"manifest": {"count": len(pairs), "sha256": hashlib.sha256(body).hexdigest()}}
    )


def verified_bundle(*pairs: dict) -> BytesIO:
    verified = BytesIO()
    catalogue.verify_bundle(BytesIO(bundle(*pairs)), verified)
    return verified


def test_bundle_has_no_surrogate_id_and_preserves_typed_values():
    original = game_pair(1001)
    (loaded,) = catalogue.records(verified_bundle(original))
    assert loaded == (original["game"], original["game_embedding"])
    assert "id" not in loaded[0]


def test_modified_bundle_with_valid_rows_fails_checksum():
    original = bundle(game_pair(1001))
    changed = original.replace(b"2024-06-01", b"2024-06-02")
    with pytest.raises(ValueError, match="manifest.*checksum"):
        catalogue.verify_bundle(BytesIO(changed), BytesIO())


def test_valid_checksum_does_not_accept_stale_vector():
    pair = game_pair(1001)
    pair["game"]["genres"] = ["Action"]
    with pytest.raises(ValueError, match="Invalid catalogue pair"):
        verified_bundle(pair)


def test_duplicate_app_ids_and_unexpected_fields_are_rejected():
    with pytest.raises(ValueError, match="unique and ascending"):
        verified_bundle(game_pair(1001), game_pair(1001))
    pair = game_pair(1001)
    pair["game"]["extra"] = "ignore me"
    with pytest.raises(ValueError, match="Unexpected catalogue columns"):
        verified_bundle(pair)


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.filterwarnings("ignore:Payload indexes have no effect in the local Qdrant")
async def test_import_is_idempotent_and_rolls_back_a_conflicting_batch(
    pg_sessions, tmp_path, monkeypatch
):
    monkeypatch.setattr(catalogue, "SessionLocal", pg_sessions)
    async with pg_sessions.begin() as db:
        await db.execute(
            text("CREATE TABLE alembic_version (version_num text PRIMARY KEY)")
        )
        await db.execute(
            text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
            {"revision": catalogue.REVISION},
        )

    await catalogue.import_catalogue(verified_bundle(game_pair(1001), game_pair(1002)))
    path = tmp_path / "catalogue.jsonl"
    exported = await catalogue.export_catalogue(path)
    verified = BytesIO()
    with path.open("rb") as source:
        manifest = catalogue.verify_bundle(source, verified)
    assert exported == manifest | {"skipped": 0}
    assert manifest["count"] == 2
    await catalogue.import_catalogue(verified)

    client = AsyncQdrantClient(location=":memory:")
    upsert = client.upsert
    timed_out = False
    writes = []

    async def upsert_once_then_timeout(collection_name, points, **kwargs):
        nonlocal timed_out
        ids = [point.id for point in points]
        writes.extend(ids)
        response = await upsert(collection_name, points, **kwargs)
        if ids == [1001] and not timed_out:
            timed_out = True
            raise ResponseHandlingException(httpx.ReadTimeout("Synthetic timeout"))
        return response

    monkeypatch.setattr(client, "upsert", upsert_once_then_timeout)
    monkeypatch.setattr(catalogue, "get_qdrant_client", lambda: client)
    assert (
        await catalogue.index_catalogue(
            verified, manifest, batch_size=1, concurrent_batches=2
        )
        == f"gamerec-hosted-{manifest['sha256'][:12]}"
    )
    assert timed_out and sorted(writes) == [1001, 1002]

    with pytest.raises(ValueError, match="conflicting for app 1001"):
        await catalogue.import_catalogue(
            verified_bundle(
                game_pair(1001, name="Conflicting title"),
                game_pair(1002),
                game_pair(1003),
            )
        )

    async with pg_sessions.begin() as db:
        names = (await db.scalars(select(Game.name))).all()
        embeddings = (
            await db.scalars(
                select(GameEmbedding.steam_app_id).order_by(GameEmbedding.steam_app_id)
            )
        ).all()
    assert names == ["A catalogue game", "A catalogue game"]
    assert embeddings == [1001, 1002]
