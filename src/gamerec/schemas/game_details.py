"""Public catalogue facts and separately authorised stored-library context."""

from datetime import date

from pydantic import BaseModel, Field, field_validator

from gamerec.schemas.user_game_preference import PreferenceValue


def readable_catalogue_labels(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    labels = [value.strip() for value in values if isinstance(value, str)]
    return list(
        dict.fromkeys(value for value in labels if value and not value.startswith("#"))
    )


class GameDetailsResponse(BaseModel):
    steam_app_id: int
    name: str
    short_description: str | None = None
    genres: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    release_date: date | None = None
    developers: list[str] = Field(default_factory=list)
    publishers: list[str] = Field(default_factory=list)
    review_score_desc: str | None = None
    total_reviews: int | None = None

    @field_validator("genres", "categories", "developers", "publishers", mode="before")
    @classmethod
    def readable_labels(cls, values: object) -> list[str]:
        return readable_catalogue_labels(values)

    @field_validator("review_score_desc")
    @classmethod
    def clean_review_label(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value is not None else None

    @field_validator("total_reviews")
    @classmethod
    def usable_review_count(cls, value: int | None) -> int | None:
        return value if value is None or value >= 0 else None


class GameLibraryContextResponse(BaseModel):
    steam_app_id: int
    owned: bool
    playtime_forever_minutes: int | None = None
    playtime_2weeks_minutes: int | None = None
    preference: PreferenceValue | None = None
    preference_writes_allowed: bool = False
