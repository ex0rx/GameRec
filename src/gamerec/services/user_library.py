from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game
from gamerec.models.user import User
from gamerec.models.user_game import UserGame
from gamerec.models.user_game_preference import UserGamePreference


async def get_user_library(
    db: AsyncSession,
    steamid64: str,
    limit: int = 50,
    offset: int = 0,
    *,
    min_playtime_minutes: int | None = None,
    preference: str | None = None,
    played_recently: bool = False,
) -> dict | None:
    query_user = select(User).where(User.steamid64 == steamid64)
    user_result = await db.execute(query_user)
    user = user_result.scalar_one_or_none()

    if user is None:
        return None

    library_rows = (
        select(UserGame, Game, UserGamePreference.preference)
        .select_from(UserGame)
        .join(Game, UserGame.steam_app_id == Game.steam_app_id)
        .outerjoin(
            UserGamePreference,
            and_(
                UserGamePreference.steamid64 == UserGame.steamid64,
                UserGamePreference.steam_app_id == UserGame.steam_app_id,
            ),
        )
        .where(UserGame.steamid64 == steamid64)
    )
    if min_playtime_minutes is not None:
        library_rows = library_rows.where(
            UserGame.playtime_forever_minutes >= min_playtime_minutes
        )
    if preference is not None:
        library_rows = library_rows.where(UserGamePreference.preference == preference)
    if played_recently:
        library_rows = library_rows.where(UserGame.playtime_2weeks_minutes > 0)

    count = (
        library_rows.with_only_columns(func.count(), maintain_column_froms=True)
        if preference is not None or min_playtime_minutes is not None or played_recently
        else select(func.count())
        .select_from(UserGame)
        .where(UserGame.steamid64 == steamid64)
    )
    total_games = (await db.execute(count)).scalar_one()
    query_user_library = (
        library_rows.order_by(UserGame.steam_app_id).offset(offset).limit(limit)
    )

    user_library_result = await db.execute(query_user_library)
    user_library = user_library_result.all()

    games = []

    for user_game, game, stored_preference in user_library:
        games.append(
            {
                "steam_app_id": game.steam_app_id,
                "name": game.name,
                "playtime_forever_minutes": user_game.playtime_forever_minutes,
                "playtime_2weeks_minutes": user_game.playtime_2weeks_minutes,
                "preference": stored_preference,
            }
        )

    return {
        "steamid64": steamid64,
        "library_last_synced_at": user.library_last_synced_at,
        "total_games": total_games,
        "limit": limit,
        "offset": offset,
        "games": games,
    }
