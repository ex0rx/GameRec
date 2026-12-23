from sqlalchemy import BigInteger, delete, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game
from gamerec.models.saved_game import SavedGame
from gamerec.schemas.saved_game import SavedGameResponse, SavedGamesResponse
from gamerec.services.user_game_preferences import GameNotFoundError


async def list_saved_games(
    db: AsyncSession, steamid64: str, limit: int = 50, offset: int = 0
) -> SavedGamesResponse:
    account = SavedGame.steamid64 == steamid64
    count_query = select(func.count()).select_from(SavedGame).where(account)
    total = (await db.execute(count_query)).scalar_one()

    games_query = (
        select(
            SavedGame.steam_app_id,
            Game.name,
            Game.genres,
            Game.release_date,
            SavedGame.created_at,
        )
        .select_from(SavedGame)
        .join(Game, Game.steam_app_id == SavedGame.steam_app_id)
        .where(account)
        .order_by(SavedGame.created_at.desc(), SavedGame.steam_app_id)
        .limit(limit)
        .offset(literal(offset, type_=BigInteger))
    )
    rows = (await db.execute(games_query)).mappings()
    games = [SavedGameResponse.model_validate(row) for row in rows]
    return SavedGamesResponse(total=total, limit=limit, offset=offset, games=games)


async def get_saved_app_ids(
    db: AsyncSession, steamid64: str, app_ids: list[int]
) -> list[int]:
    query = (
        select(SavedGame.steam_app_id)
        .where(SavedGame.steamid64 == steamid64, SavedGame.steam_app_id.in_(app_ids))
        .order_by(SavedGame.steam_app_id)
    )
    return list((await db.scalars(query)).all())


async def _require_game(db: AsyncSession, steam_app_id: int) -> None:
    if (
        await db.scalar(
            select(Game.steam_app_id).where(Game.steam_app_id == steam_app_id)
        )
        is None
    ):
        raise GameNotFoundError()


async def save_game(db: AsyncSession, steamid64: str, steam_app_id: int) -> None:
    await _require_game(db, steam_app_id)
    await db.execute(
        insert(SavedGame)
        .values(steamid64=steamid64, steam_app_id=steam_app_id)
        .on_conflict_do_nothing(
            index_elements=[SavedGame.steamid64, SavedGame.steam_app_id]
        )
    )


async def remove_saved_game(
    db: AsyncSession, steamid64: str, steam_app_id: int
) -> None:
    await _require_game(db, steam_app_id)
    await db.execute(
        delete(SavedGame).where(
            SavedGame.steamid64 == steamid64, SavedGame.steam_app_id == steam_app_id
        )
    )
