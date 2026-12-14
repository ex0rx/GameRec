"""Minimal public stored-title suggestions."""

from pydantic import BaseModel, ConfigDict


class TitleSuggestion(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    steam_app_id: int
    name: str


class TitleSuggestionsResponse(BaseModel):
    suggestions: list[TitleSuggestion]
