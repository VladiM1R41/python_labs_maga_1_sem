"""Каждый тест работает в собственной пустой схеме той же базы."""

import asyncio
from dataclasses import asdict, replace
from secrets import token_urlsafe

import pytest

pytest.importorskip("alembic")
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import async_sessionmaker

from school_backend.analysis import Catalog
from school_backend.api import create_app
from school_backend.auth import Principal
from school_backend.jobs import AnalysisJob, JobError, Limits, Status
from school_backend.postgres import PostgresRepository
from school_backend.runners import ControlledRunner
from school_backend.service import JobService
from school_lab.errors import SubmissionError

pytestmark = pytest.mark.asyncio


def migrate(connection, revision="head"):
    config = Config("alembic.ini")
    config.attributes["connection"] = connection
    if revision == "base":
        command.downgrade(config, revision)
    else:
        command.upgrade(config, revision)


async def test_migrations(engine):
    def tables(connection):
        return set(inspect(connection).get_table_names()) - {"alembic_version"}

    async with engine.begin() as conn:
        original = await conn.run_sync(tables)
        assert original == {"submissions", "analysis_jobs", "analysis_reports", "job_attempts", "teacher_decisions"}
        await conn.run_sync(migrate, "base")
        assert not await conn.run_sync(tables)
        await conn.run_sync(migrate)
        assert await conn.run_sync(tables) == original


@pytest.fixture
def repo(engine):
    return PostgresRepository(async_sessionmaker(engine, expire_on_commit=False))


@pytest.fixture
def catalog(data_dir):
    return Catalog.load(data_dir)


async def start(service, sid, key, analyzer="length"):
    return await service.enqueue(sid, analyzer, user="one", idempotency_key=key)


async def test_history_and_keys_after_restart(engine, repo, catalog, raw_submission):
    sid = raw_submission["submission_id"]
    runner = ControlledRunner()
    runner.release.set()
    runner.fail.add(sid)
    async with JobService(repo, catalog, runner=runner) as service:
        accepted = await service.submit(raw_submission)
        with pytest.raises(SubmissionError):
            await service.submit({**raw_submission, "text": "изменение"})
        failed = await start(service, sid, "first")
        await service.wait_idle()
        runner.fail.clear()
        second = await start(service, sid, "second")
        await service.wait_idle()
        reports = await service.get_reports(sid)
        assert len(reports) == 1 and second.attempt_no == 2

    await engine.dispose()
    fresh = PostgresRepository(async_sessionmaker(engine))
    async with JobService(fresh, catalog, runner=runner) as service:
        assert (await service.submit(raw_submission)).status == "duplicate"
        assert await fresh.submission(sid) == accepted.submission
        assert (await service.get_job(failed.job_id)).status == Status.FAILED
        assert (await start(service, sid, "first")).job_id == failed.job_id
        assert (await start(service, sid, "second")).status == Status.SUCCEEDED
        with pytest.raises(JobError, match="Ключ"):
            await start(service, sid, "second", "template")
        assert await service.get_reports(sid) == reports
        assert runner.started.qsize() == 2


async def test_recover_pending_and_interrupted(repo, catalog, raw_submission):
    runner = ControlledRunner()
    sid = raw_submission["submission_id"]
    async with asyncio.timeout(10):
        async with JobService(repo, catalog, Limits(1, 1), runner) as service:
            accepted = await service.submit(raw_submission)
            first = await start(service, sid, "first")
            await runner.started.get()
            waiting = await start(service, sid, "waiting")
            with pytest.raises(JobError, match="заполнена"):
                await start(service, sid, "later")
        assert (await repo.job(waiting.job_id)).status == Status.QUEUED
        assert (await repo.job(first.job_id)).error_code == "interrupted"
        # Имитация состояния после аварийного выхода без вызова close().
        job = AnalysisJob(sid, accepted.content_hash, "template", "1.0", "cfg", "one", "lost", 1)
        await repo.insert(job)
        await repo.save(job.transition(Status.RUNNING))
        runner.release.set()
        async with JobService(repo, catalog, runner=runner) as service:
            await service.wait_idle()
            lost = await service.get_job(job.job_id)
            assert lost.status == Status.FAILED and lost.error_code == "interrupted"
            assert (await service.get_job(waiting.job_id)).status == Status.SUCCEEDED
            assert len(await service.get_reports(sid)) == 1
            assert (await start(service, sid, "later")).attempt_no == 3
            await service.wait_idle()


async def test_report_insert_rolls_back_status(repo, catalog, raw_submission, monkeypatch):
    runner = ControlledRunner()
    runner.release.set()
    original = runner.run
    sid = raw_submission["submission_id"]

    async def duplicate_id(request):
        return replace(await original(request), report_id="same-report")

    monkeypatch.setattr(runner, "run", duplicate_id)
    async with asyncio.timeout(10), JobService(repo, catalog, Limits(1, 3), runner) as service:
        await service.submit(raw_submission)
        first = await start(service, sid, "a")
        second = await start(service, sid, "b")
        await service.wait_idle()
        assert (await repo.job(first.job_id)).status == Status.SUCCEEDED
        # INSERT нарушил первичный ключ после UPDATE. Повторный UPDATE возможен только из running.
        failed = await repo.job(second.job_id)
        assert failed.status == Status.FAILED and failed.error_code == "report_save_failed"
        assert len(await repo.reports(sid)) == 1
        monkeypatch.setattr(runner, "run", original)
        retry = await start(service, sid, "c")
        await service.wait_idle()
        assert (await repo.job(retry.job_id)).status == Status.SUCCEEDED
        assert len(await repo.reports(sid)) == 2


async def test_real_reports_and_changed_configuration(repo, catalog, data_dir):
    item = catalog.groups["squares"][0]
    async with asyncio.timeout(30), JobService(repo, catalog) as service:
        await service.submit(asdict(item))
        for name in ("length", "template", "similarity"):
            created = await start(service, item.submission_id, name, name)
            restored = await repo.job(created.job_id)
            assert restored.config_snapshot == created.config_snapshot
            if name == "similarity":
                assert restored.config_snapshot["threshold"] == catalog.threshold
        await service.wait_idle()
        reports = {r.analyzer_id: r for r in await repo.reports(item.submission_id)}
        assert set(reports) == {"length", "template", "similarity"}
        assert reports["similarity"].findings[0].evidence[0].submission_id == item.submission_id
    async with JobService(repo, Catalog.load(data_dir, threshold=.8)) as service:
        with pytest.raises(JobError, match="Ключ"):
            await start(service, item.submission_id, "similarity", "similarity")


async def test_http_report_after_restart(engine, catalog, raw_submission):
    auth = token_urlsafe()
    principals = {auth: Principal(raw_submission["student_id"], "student")}
    headers = {"Authorization": f"Bearer {auth}", "Idempotency-Key": "repeat"}
    submission_path = "/submissions/" + raw_submission["submission_id"]
    payload = {"analyzer_id": "length"}

    async def open_and_run(first_run):
        repo = PostgresRepository(async_sessionmaker(engine))
        service = JobService(repo, catalog)
        app = create_app(service, principals)
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                                   headers=headers) as api:
                if first_run:
                    assert (await api.post("/submissions", json=raw_submission)).status_code == 201
                result = await api.post(submission_path + "/analysis", json=payload)
                assert result.status_code == 202
                job_id = result.json()["job_id"]
                await service.wait_idle()
                status = (await api.get("/jobs/" + job_id)).json()
                assert status["status"] == "succeeded"
                reports = (await api.get(submission_path + "/reports")).json()
                assert len(reports) == 1
                return status, reports

    async with asyncio.timeout(30):
        before = await open_and_run(True)
        await engine.dispose()
        assert await open_and_run(False) == before


async def test_cancellation_persists_and_rejects_late_write(repo, catalog, raw_submission):
    runner = ControlledRunner()
    sid = raw_submission["submission_id"]
    async with asyncio.timeout(10), JobService(repo, catalog, Limits(1, 1), runner) as service:
        await service.submit(raw_submission)
        first = await start(service, sid, "first")
        await runner.started.get()
        running = await service.get_job(first.job_id)
        waiting = await start(service, sid, "waiting")
        await service.cancel(waiting.job_id)
        await service.cancel(first.job_id)
        with pytest.raises(JobError, match="изменилось"):
            await repo.save(running.transition(Status.FAILED, JobError("stale", "Поздняя запись")))
    async with JobService(repo, catalog, runner=runner) as new:
        for job in (waiting, first):
            assert (await new.get_job(job.job_id)).status == Status.CANCELLED
        assert not await new.get_reports(sid)
        assert not runner.active and runner.started.empty()


async def test_restart_after_storage_failure(repo, catalog, raw_submission, monkeypatch):
    runner = ControlledRunner()
    runner.release.set()
    sid = raw_submission["submission_id"]

    async def unavailable(job, report=None):
        raise ConnectionError

    async with asyncio.timeout(10):
        with monkeypatch.context() as patch:
            patch.setattr(repo, "save", unavailable)
            async with JobService(repo, catalog, runner=runner) as service:
                await service.submit(raw_submission)
                job = await start(service, sid, "recover")
                with pytest.raises(JobError, match="хранилища"):
                    await service.wait_idle()
                assert (await repo.job(job.job_id)).status == Status.QUEUED
                assert runner.started.empty()

        async with JobService(repo, catalog, runner=runner) as restarted:
            await restarted.wait_idle()
            restored = await start(restarted, sid, "recover")
            assert restored.job_id == job.job_id and restored.status == Status.SUCCEEDED
            assert runner.started.qsize() == 1
            assert len(await restarted.get_reports(sid)) == 1


async def test_upgrade_from_lab3(engine, catalog, raw_submission):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import insert

    from school_backend.analysis import analyze
    from school_backend.tables import jobs, metadata, reports, submissions
    from school_lab.validation import parse_submission

    item = parse_submission(raw_submission)
    request = catalog.prepare(item, "length")
    report = analyze(request)
    job = AnalysisJob(item.submission_id, report.submission_hash, "length", report.analyzer_version,
                      report.config_hash, "owner", "old-key", 1)
    final = job.transition(Status.RUNNING).transition(Status.SUCCEEDED)
    fields = asdict(final)
    for name in ("deadline_at", "correlation_id"):
        fields.pop(name)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, "base")
        await conn.run_sync(migrate, "0002")
        await conn.execute(insert(submissions).values(submission_id=item.submission_id,
                           submission_hash=report.submission_hash, payload=asdict(item)))
        await conn.execute(insert(jobs).values(**fields))
        await conn.execute(insert(reports).values(report_id=report.report_id, job_id=job.job_id,
                                                   payload=asdict(report)))
        await conn.run_sync(migrate)
        await conn.run_sync(migrate)
        def compare(connection):
            return compare_metadata(MigrationContext.configure(connection), metadata)
        assert not await conn.run_sync(compare)
    repo = PostgresRepository(async_sessionmaker(engine))
    assert await repo.submission(item.submission_id) == item
    assert (await repo.lookup("owner", "old-key")) == replace(final, correlation_id=job.job_id)
    assert await repo.reports(item.submission_id) == [report]
    assert await repo.attempts(job.job_id) == []
