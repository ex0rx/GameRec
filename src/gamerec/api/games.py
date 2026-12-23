import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.db import get_db
from gamerec.models.game import Game
from gamerec.schemas.game_details import GameDetailsResponse
from gamerec.services.game_details import get_game_details

router = APIRouter(
    prefix="/games",
    tags=["games"],
)


@router.get("/{steam_app_id}", response_model=GameDetailsResponse)
async def get_game_details_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    steam_app_id: Annotated[int, Path(gt=0, le=2**31 - 1)],
) -> GameDetailsResponse:
    try:
        game = await get_game_details(db, steam_app_id)
    except (SQLAlchemyError, OSError) as exc:
        logging.getLogger(__name__).warning(
            "Game storage failed (%s)", type(exc).__name__
        )
        raise HTTPException(
            503, detail="Game details temporarily unavailable"
        ) from None
    if game is None:
        raise HTTPException(404, detail="Game not found")
    return game


@router.get("/")
async def get_games(
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    result = await db.execute(
        select(Game).order_by(Game.id).limit(limit).offset(offset)
    )

    games = result.scalars().all()

    total = await db.scalar(select(func.count()).select_from(Game))

    return {
        "items": games,
        "limit": limit,
        "offset": offset,
        "total": total,
    }
