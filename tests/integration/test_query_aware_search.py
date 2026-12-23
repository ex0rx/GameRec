import pytest

from gamerec.models.game import Game
from gamerec.services import query_aware_search as service

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_postgres_title_pattern_preserves_normalized_exact_matches(pg_sessions):
    async with pg_sessions() as db, db.begin():
        db.add_all(
            [
                Game(steam_app_id=101, name="Counter-Strike 2", total_reviews=500),
                Game(steam_app_id=102, name="Counter Strike 2 DLC", total_reviews=1000),
                Game(steam_app_id=103, name="Counter Strike 2", total_reviews=49),
                Game(
                    steam_app_id=104, name="Monster Hunter: World™", total_reviews=200
                ),
            ]
        )
    async with pg_sessions() as db:
        for query, app_id in [("Counter Strike 2", 101), ("Monster Hunter World", 104)]:
            result = await service.read_catalogue_candidates(
                db, service.exact_title_statement(query, 100)
            )
            assert [row["steam_app_id"] for row in result] == [app_id]


async def test_postgres_exact_label_membership_excludes_nearby_labels(pg_sessions):
    async with pg_sessions() as db, db.begin():
        db.add_all(
            [
                Game(
                    steam_app_id=201,
                    name="Label A",
                    categories=["Online Co-op"],
                    total_reviews=200,
                ),
                Game(
                    steam_app_id=202,
                    name="Label B",
                    categories=["Co-op Server"],
                    total_reviews=500,
                ),
                Game(
                    steam_app_id=203,
                    name="Label C",
                    categories=["Multi-player"],
                    total_reviews=900,
                ),
                Game(
                    steam_app_id=204,
                    name="Label D",
                    categories=["LAN Co-op"],
                    total_reviews=99,
                ),
                Game(
                    steam_app_id=205,
                    name="Label E",
                    categories=None,
                    total_reviews=1000,
                ),
                Game(
                    steam_app_id=206,
                    name="Label F",
                    categories={"Online Co-op": True},
                    total_reviews=2000,
                ),
            ]
        )
    async with pg_sessions() as db:
        label = service.interpret_query("co-op").standalone
        assert label is not None
        rows = await service.read_catalogue_candidates(
            db, service.metadata_statement(label, 100)
        )
        assert [row["steam_app_id"] for row in rows] == [201]
