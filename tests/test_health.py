import asyncio
from secrets import token_urlsafe
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("fastapi")
from httpx import ASGITransport, AsyncClient

from school_backend.analysis import Catalog
from school_backend.api import create_app
from school_backend.auth import ACCOUNTS
from school_backend.repository import MemoryRepository
from school_backend.service import JobService
from school_reliability.retry import RetryPolicy

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("at_start", [True, False])
async def test_health_and_access(data_dir, at_start, caplog):
    repo = MemoryRepository()
    token, teacher = token_urlsafe(), token_urlsafe()
    auth = {token: ACCOUNTS["STUDENT_1_TOKEN"], teacher: ACCOUNTS["TEACHER_1_TOKEN"]}
    if at_start:
        repo.recover = AsyncMock(side_effect=ConnectionError("private-password"))
    service = JobService(repo, Catalog.load(data_dir), policy=RetryPolicy(base_delay=0))
    app = create_app(service, auth)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            ready = await api.get("/health/ready")
            assert ready.status_code == (503 if at_start else 200)
            if at_start:
                assert repo.recover.await_count == 3
            repo.ping = AsyncMock(side_effect=ConnectionError())
            assert (await api.get("/health/live")).status_code == 200
            assert (await api.get("/health/ready")).status_code == 503
            repo.ping = AsyncMock(return_value=True)
            assert (await api.get("/health/ready")).status_code == ready.status_code
            for key, code in ((token, 403), (teacher, 200)):
                r = await api.get("/diagnostics/summary", headers={"Authorization": f"Bearer {key}"})
                assert r.status_code == code
                assert key not in r.text and key not in caplog.text
            assert "private-password" not in caplog.text


async def test_live_during_recovery(data_dir, monkeypatch):
    from contextlib import asynccontextmanager

    import school_backend.api as backend

    gate = asyncio.Event()
    repo = MemoryRepository()

    async def recover():
        await gate.wait()
        return []

    @asynccontextmanager
    async def sessions(_):
        yield None

    repo.recover = recover
    monkeypatch.setattr(backend, "database_url", lambda: None)
    monkeypatch.setattr(backend, "database_sessions", sessions)
    monkeypatch.setattr(backend, "PostgresRepository", lambda _: repo)
    monkeypatch.setattr(backend, "configure_logging", lambda: None)
    app = create_app(principals={})
    async with app.router.lifespan_context(app):
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
                assert (await api.get("/health/live")).status_code == 200
                assert (await api.get("/health/ready")).status_code == 503
                gate.set()
                await app.state.startup
                assert (await api.get("/health/ready")).status_code == 200
        finally:
            gate.set()


async def test_unreachable_postgres(data_dir):
    import socket

    pytest.importorskip("asyncpg")
    from sqlalchemy import URL

    from school_backend.database import database_sessions
    from school_backend.postgres import PostgresRepository

    # Порт занят нашим сокетом, который не принимает подключения.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = URL.create("postgresql+asyncpg", host="127.0.0.1", port=sock.getsockname()[1])
        async with database_sessions(url) as sessions:
            service = JobService(PostgresRepository(sessions), Catalog.load(data_dir),
                                 policy=RetryPolicy(max_attempts=1))
            app = create_app(service, {})
            async with app.router.lifespan_context(app):
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
                    assert (await api.get("/health/live")).status_code == 200
                    assert (await api.get("/health/ready")).status_code == 503
