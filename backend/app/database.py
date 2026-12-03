from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

# hide_parameters: los errores y el echo muestran el SQL sin los valores. Si no, una consulta
# que falla deja en los logs lo que llevaba como parámetro: las llaves S6 del ETL
# (cifrado_s6.py), hashes de claves o secretos de MFA (hallazgo del 2026-12-03).
engine = create_async_engine(
    settings.database_url, echo=settings.environment == "development", hide_parameters=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
