from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from gamerec.core.config import settings

engine = create_async_engine(
    settings.database_url,
    hide_parameters=True,
    **(
        {"pool_pre_ping": True, "pool_size": 3, "max_overflow": 2, "pool_timeout": 5}
        if settings.environment == "production"
        else {}
    ),
)

SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with SessionLocal() as session:
        yield session
