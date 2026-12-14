import asyncio
import sys
from dataclasses import replace
from pathlib import Path
from secrets import token_urlsafe
from time import perf_counter

import pytest

pytest.importorskip("alembic")
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import async_sessionmaker

from school_backend.analysis import Catalog
from school_backend.api import create_app
from school_backend.auth import Principal
from school_backend.jobs import JobError, Limits, Status
from school_backend.postgres import PostgresRepository
from school_backend.runners import ControlledRunner
from school_backend.service import JobService
from school_lab.validation import parse_submission
from school_reliability.retry import RetryPolicy

pytestmark = pytest.mark.asyncio


async def crash_run(engine, raw, point, key):
    async with engine.connect() as conn:
        schema = await conn.scalar(text("select current_schema()"))
    repo = PostgresRepository(async_sessionmaker(engine))
    sid = "crash-example"
    await repo.accept(parse_submission({**raw, "submission_id": sid, "student_id": "student-001"}))
    worker = Path(__file__).with_name("crash_worker.py")
    process = await asyncio.create_subprocess_exec(sys.executable, "-B", str(worker), schema, point, key)
    try:
        assert await asyncio.wait_for(process.wait(), 30) == (41 if point == "before" else 42)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    old = await repo.lookup("student-001", key)
    assert old.status == ("running" if point == "before" else "succeeded")
    before = len(await repo.reports(sid))
    await engine.dispose()
    token = token_urlsafe()
    service = JobService(repo, Catalog.load(Path("data")))
    app = create_app(service, {token: Principal("student-001", "student")})
    start = perf_counter()
    async with app.router.lifespan_context(app):
        await service.wait_idle()
        elapsed = perf_counter() - start
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
            response = await api.post(f"/submissions/{sid}/analysis", json={"analyzer_id": "length"},
                                      headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key})
            assert response.status_code == 202
            assert response.json()["job_id"] == old.job_id and response.json()["status"] == "succeeded"
        history = await repo.attempts(old.job_id)
        assert [a.status for a in history] == (["failed", "succeeded"] if point == "before" else ["succeeded"])
        if point == "before":
            assert history[0].error_code == "interrupted"
        reports = await repo.reports(sid)
        assert len(reports) == before + int(point == "before")
        final = await repo.job(old.job_id)
        assert final.correlation_id == old.correlation_id
        await repo.save(final, reports[-1])
        with pytest.raises(JobError):
            await repo.save(final, replace(reports[-1], report_id="different"))
        assert await repo.reports(sid) == reports
    return {"recovery_ms": round(elapsed * 1000, 3), "attempts": len(history),
            "reports": len(reports) - before + int(point == "after"), "status": final.status}


@pytest.mark.parametrize("point", ["before", "after"])
async def test_crash(engine, raw_submission, point):
    await crash_run(engine, raw_submission, point, "original")


async def storage_run(engine, raw, point, key):
    runner = ControlledRunner()
    runner.release.set()

    class WriteSession(Session):
        injected = False

    @event.listens_for(WriteSession, "before_commit")
    def lost_connection(session):
        if point == "before" and not WriteSession.injected and session.info.get("writing_report"):
            WriteSession.injected = True
            raise ConnectionError("simulated commit failure")

    @event.listens_for(WriteSession, "do_orm_execute")
    def mark_report(execution):
        if execution.is_insert and execution.statement.table.name == "analysis_reports":
            execution.session.info["writing_report"] = True

    class FaultyRepo(PostgresRepository):
        async def save(self, job, report=None):
            await super().save(job, report)
            if point == "after" and report and not WriteSession.injected:
                WriteSession.injected = True
                raise ConnectionError("lost commit acknowledgement")

    repo = FaultyRepo(async_sessionmaker(engine, sync_session_class=WriteSession))
    async with JobService(repo, Catalog.load(Path("data")), runner=runner, policy=RetryPolicy(base_delay=0)) as svc:
        item = (await svc.submit({**raw, "submission_id": key})).submission
        job = await svc.enqueue(key, "length", user="u", idempotency_key=key)
        await svc.wait_idle()
        repeated = await svc.enqueue(key, "length", user="u", idempotency_key=key)
        assert repeated == await svc.get_job(job.job_id)
        assert WriteSession.injected and repeated.status == "succeeded" and runner.started.qsize() == 1
        assert len(await svc.get_reports(key)) == 1
        assert (await svc.diagnostics((item.assignment_id,)))["attempts"] >= 1
        assert (await svc.diagnostics(("other",)))["jobs"] == 0
        return {"computations": runner.started.qsize(), "reports": len(await svc.get_reports(key)),
                "status": repeated.status}


@pytest.mark.parametrize("point", ["before", "after"])
async def test_storage_commit(engine, raw_submission, point):
    await storage_run(engine, raw_submission, point, "check")


async def test_lost_cancel_and_other_storage_failure(engine, raw_submission):
    class FaultyRepo(PostgresRepository):
        lost = False

        async def save(self, job, report=None):
            if job.status == "running" and job.idempotency_key == "blocked":
                raise ConnectionError
            await super().save(job, report)
            if job.status == "cancelled" and not self.lost:
                self.lost = True
                raise ConnectionError

    repo = FaultyRepo(async_sessionmaker(engine))
    runner = ControlledRunner()
    catalog = Catalog.load(Path("data"))
    policy = RetryPolicy(base_delay=0)
    async with asyncio.timeout(10), JobService(repo, catalog, Limits(2, 2), runner, policy) as svc:
        sid = (await svc.submit(raw_submission)).submission.submission_id

        async def start(key):
            return await svc.enqueue(sid, "length", user="one", idempotency_key=key)

        a, b = await start("a"), await start("b")
        await runner.started.get()
        await runner.started.get()
        waiting = await start("waiting")
        assert (await svc.cancel(waiting.job_id)).status == "cancelled"
        assert repo.lost
        await svc.cancel(b.job_id)
        blocked = await start("blocked")
        with pytest.raises(JobError, match="хранилища"):
            await svc.wait_idle()
        assert not await svc.ready()
        assert (await svc.cancel(a.job_id)).status == Status.CANCELLED
        assert (await repo.job(blocked.job_id)).status == Status.QUEUED
    runner.release.set()
    async with JobService(PostgresRepository(async_sessionmaker(engine)), catalog, runner=runner) as svc:
        await svc.wait_idle()
        assert (await svc.get_job(blocked.job_id)).status == "succeeded"
        assert len(await svc.get_reports(sid)) == 1


@pytest.mark.parametrize(("expired", "limit", "expected"), [
    (True, 3, "timed_out"), (False, 1, "failed"), (False, 3, "succeeded"),
])
async def test_restart_budget(engine, raw_submission, expired, limit, expected):
    from datetime import UTC, datetime, timedelta

    from school_backend.jobs import AnalysisJob

    repo = PostgresRepository(async_sessionmaker(engine))
    catalog = Catalog.load(Path("data"))
    accepted = await repo.accept(parse_submission(raw_submission))
    sid = accepted.submission.submission_id
    request = catalog.prepare(accepted.submission, "length")
    job = AnalysisJob(sid, accepted.content_hash, "length", request.analyzer_version,
                      request.context.config_hash, "student", "key", 1)
    await repo.insert(job)
    end = datetime.now(UTC) + timedelta(seconds=-1 if expired else 20)
    await repo.save(replace(job.transition(Status.RUNNING), deadline_at=end))
    runner = ControlledRunner()
    runner.release.set()
    async with JobService(repo, catalog, runner=runner, policy=RetryPolicy(max_attempts=limit)) as svc:
        await svc.wait_idle()
        state = await svc.get_job(job.job_id)
        assert state.status == expected and state.deadline_at == end
        assert runner.started.qsize() == int(expected == "succeeded")
        assert (await repo.attempts(job.job_id))[0].error_code == "interrupted"
