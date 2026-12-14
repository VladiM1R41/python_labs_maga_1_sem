"""Исполняется только как отдельный процесс интеграционного теста."""
import asyncio
import os
import re
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from school_backend.analysis import Catalog
from school_backend.database import database_url
from school_backend.postgres import PostgresRepository
from school_backend.service import JobService


async def crash(schema: str, point: str, key: str) -> None:
    if not re.fullmatch("test_lab3_[a-f0-9]{32}", schema) or point not in {"before", "after"}:
        raise ValueError("Требуется изолированная схема теста")
    engine = create_async_engine(database_url(), hide_parameters=True,
                                 connect_args={"server_settings": {"search_path": schema}})
    async with engine.connect() as conn:
        assert await conn.scalar(text("select current_schema()")) == schema

    class InterruptedRepo(PostgresRepository):
        async def save(self, job, report=None):
            if report is not None and point == "before":
                os._exit(41)
            await super().save(job, report)
            if report is not None and point == "after":
                os._exit(42)

    repo = InterruptedRepo(async_sessionmaker(engine))
    async with JobService(repo, Catalog.load(Path("data"))) as service:
        await service.enqueue("crash-example", "length", user="student-001", idempotency_key=key)
        await service.wait_idle()
    raise AssertionError("Точка аварии не достигнута")


if __name__ == "__main__":
    asyncio.run(crash(*sys.argv[1:]))
