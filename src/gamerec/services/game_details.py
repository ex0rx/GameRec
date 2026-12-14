"""Read one catalogue game without enrichment or recommendation dependencies."""

from html.parser import HTMLParser

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game
from gamerec.models.user_game import UserGame
from gamerec.models.user_game_preference import UserGamePreference
from gamerec.schemas.game_details import GameDetailsResponse, GameLibraryContextResponse


class _DescriptionText(HTMLParser):
    """Extract inert text only; parsing never loads remote resources."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"script", "style"}:
            self.ignored_depth += 1
        elif not self.ignored_depth and tag in {
            "br",
            "p",
            "div",
            "li",
            "h1",
            "h2",
            "h3",
        }:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.ignored_depth = max(0, self.ignored_depth - 1)
        elif not self.ignored_depth and tag in {"p", "div", "li", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.ignored_depth:
            self.parts.append(data)


def plain_description(value: str | None) -> str | None:
    if not value:
        return None
    parser = _DescriptionText()
    parser.feed(value)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line) or None


async def get_game_details(
    db: AsyncSession, steam_app_id: int
) -> GameDetailsResponse | None:
    statement = (
        select(
            Game.steam_app_id,
            Game.name,
            Game.short_description,
            Game.genres,
            Game.categories,
            Game.release_date,
            Game.developers,
            Game.publishers,
            Game.review_score_desc,
            Game.total_reviews,
        )
        .where(Game.steam_app_id == steam_app_id)
        .execution_options(autoflush=False)
    )
    row = (await db.execute(statement)).mappings().one_or_none()
    if row is None:
        return None
    return GameDetailsResponse.model_validate(
        {
            **row,
            "short_description": plain_description(row["short_description"]),
        }
    )


async def get_game_library_context(
    db: AsyncSession, steamid64: str, steam_app_id: int
) -> GameLibraryContextResponse | None:
    statement = (
        select(
            Game.steam_app_id,
            UserGame.steam_app_id.label("owned_app_id"),
            UserGame.playtime_forever_minutes,
            UserGame.playtime_2weeks_minutes,
            UserGamePreference.preference,
        )
        .outerjoin(
            UserGame,
            and_(
                UserGame.steam_app_id == Game.steam_app_id,
                UserGame.steamid64 == steamid64,
            ),
        )
        .outerjoin(
            UserGamePreference,
            and_(
                UserGamePreference.steam_app_id == UserGame.steam_app_id,
                UserGamePreference.steamid64 == UserGame.steamid64,
            ),
        )
        .where(Game.steam_app_id == steam_app_id)
        .execution_options(autoflush=False)
    )
    row = (await db.execute(statement)).mappings().one_or_none()
    if row is None:
        return None
    owned = row["owned_app_id"] is not None
    return GameLibraryContextResponse(
        steam_app_id=row["steam_app_id"],
        owned=owned,
        playtime_forever_minutes=row["playtime_forever_minutes"] if owned else None,
        playtime_2weeks_minutes=row["playtime_2weeks_minutes"] if owned else None,
        preference=row["preference"] if owned else None,
        preference_writes_allowed=owned,
    )
