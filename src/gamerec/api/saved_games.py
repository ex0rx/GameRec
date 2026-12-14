from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.api.auth import get_current_user
from gamerec.api.users import account_storage_error
from gamerec.core.auth_security import require_trusted_origin
from gamerec.db import get_db
from gamerec.models.user import User
from gamerec.schemas.saved_game import SavedGamesResponse, SavedGameStatusResponse
from gamerec.services.saved_games import (
    get_saved_app_ids,
    list_saved_games,
    remove_saved_game,
    save_game,
)
from gamerec.services.user_game_preferences import GameNotFoundError

router = APIRouter(prefix="/users/me/saved-games", tags=["saved games"])

AppId = Annotated[int, Field(gt=0, le=2**31 - 1)]
AppIdPath = Annotated[int, Path(gt=0, le=2**31 - 1)]


@router.get("", response_model=SavedGamesResponse)
async def list_saved_games_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> SavedGamesResponse:
    try:
        return await list_saved_games(db, current_user.steamid64, limit, offset)
    except (SQLAlchemyError, OSError) as exc:
        raise account_storage_error(exc) from None


@router.get("/status", response_model=SavedGameStatusResponse)
async def saved_game_status_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    app_ids: Annotated[list[AppId], Query(min_length=1, max_length=100)],
) -> SavedGameStatusResponse:
    try:
        saved_app_ids = await get_saved_app_ids(db, current_user.steamid64, app_ids)
    except (SQLAlchemyError, OSError) as exc:
        raise account_storage_error(exc) from None
    return SavedGameStatusResponse(saved_app_ids=saved_app_ids)


async def _update_saved_game(
    request: Request,
    db: AsyncSession,
    current_user: User,
    steam_app_id: int,
    operation: Callable[[AsyncSession, str, int], Awaitable[None]],
) -> None:
    require_trusted_origin(request)
    try:
        async with db.begin():
            await operation(db, current_user.steamid64, steam_app_id)
    except GameNotFoundError:
        raise HTTPException(
            404, detail={"code": "game_not_found", "message": "Game not found."}
        ) from None
    except (SQLAlchemyError, OSError) as exc:
        raise account_storage_error(exc) from None


@router.put("/{steam_app_id}", status_code=204)
async def save_game_endpoint(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    steam_app_id: AppIdPath,
) -> None:
    await _update_saved_game(request, db, current_user, steam_app_id, save_game)


@router.delete("/{steam_app_id}", status_code=204)
async def remove_saved_game_endpoint(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    steam_app_id: AppIdPath,
) -> None:
    await _update_saved_game(request, db, current_user, steam_app_id, remove_saved_game)
