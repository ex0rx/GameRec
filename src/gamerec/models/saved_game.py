from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from gamerec.db import Base


class SavedGame(Base):
    __tablename__ = "saved_games"

    steamid64: Mapped[str] = mapped_column(
        String(255),
        ForeignKey("users.steamid64", ondelete="CASCADE"),
        primary_key=True,
    )
    steam_app_id: Mapped[int] = mapped_column(
        ForeignKey("games.steam_app_id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "ix_saved_games_account_created_app",
            steamid64,
            created_at.desc(),
            steam_app_id,
        ),
    )
