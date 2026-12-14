import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def database_url(env_file: Path = Path(".env")) -> URL:
    settings = dotenv_values(env_file, interpolate=False)

    def required(name: str) -> str:
        value = os.environ.get(name, settings.get(name))
        if not value:
            raise ValueError(f"Не задана переменная {name}")
        return value

    port = required("POSTGRES_PORT")
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("POSTGRES_PORT должен быть числом от 1 до 65535")

    return URL.create(
        "postgresql+asyncpg",
        host=required("POSTGRES_HOST"),
        port=int(port),
        database=required("POSTGRES_DB"),
        username=required("POSTGRES_USER"),
        password=required("POSTGRES_PASSWORD"),
    )


@asynccontextmanager
async def database_sessions(url: URL) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(url, hide_parameters=True, pool_pre_ping=True, pool_timeout=2,
                                 connect_args={"timeout": 2, "command_timeout": 3})
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
