from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator

from gamerec.schemas.game_details import readable_catalogue_labels


class SavedGameResponse(BaseModel):
    steam_app_id: int
    name: str
    genres: Annotated[list[str], BeforeValidator(readable_catalogue_labels)]
    release_date: date | None
    created_at: datetime


class SavedGamesResponse(BaseModel):
    total: int
    limit: int
    offset: int
    games: list[SavedGameResponse]


class SavedGameStatusResponse(BaseModel):
    saved_app_ids: list[int]
