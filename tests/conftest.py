import json
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio

from school_lab.acceptance import InMemorySubmissionRepository, SubmissionService
from school_lab.validation import BackendAdapter


@pytest.fixture
def data_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def raw_submission(data_dir: Path) -> dict[str, object]:
    with (data_dir / "submissions.jsonl").open(encoding="utf-8") as source:
        return json.loads(next(source))


@pytest.fixture
def repository() -> InMemorySubmissionRepository:
    return InMemorySubmissionRepository()


@pytest.fixture
def adapter(repository: InMemorySubmissionRepository) -> BackendAdapter:
    return BackendAdapter(SubmissionService(repository))


def pytest_addoption(parser):
    parser.addoption("--reliability-output", help="Каталог результатов эксперимента ЛР 4")
    parser.addoption("--postgres", action="store_true", help="Проверить БД во временных схемах PostgreSQL")


@pytest_asyncio.fixture
async def engine(request):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.schema import CreateSchema, DropSchema

    from school_backend.database import database_url

    def migrate(connection):
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    if not request.config.getoption("--postgres"):
        pytest.skip("Для интеграционных проверок добавьте --postgres")
    url = database_url()
    schema = "test_lab3_" + uuid4().hex
    db = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}},
                             hide_parameters=True)
    try:
        async with db.begin() as conn:
            await conn.execute(CreateSchema(schema))
            assert await conn.scalar(text("select current_schema()")) == schema
        try:
            async with db.begin() as conn:
                await conn.run_sync(migrate)
            yield db
        finally:
            async with db.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
    finally:
        await db.dispose()
