import asyncio
import json
import logging
from unittest.mock import AsyncMock

import pytest

from school_backend.analysis import Catalog
from school_backend.jobs import Status
from school_backend.repository import MemoryRepository
from school_backend.runners import ControlledRunner
from school_backend.service import JobService
from school_reliability.retry import RetryPolicy, TransientError, transient


@pytest.mark.parametrize("kwargs", [
    {"max_attempts": 0}, {"max_attempts": True}, {"jitter": 1.5},
    {"base_delay": -1}, {"max_delay": float("inf")}, {"max_delay": .1},
])
def test_bad_policy(kwargs):
    with pytest.raises(ValueError):
        RetryPolicy(**kwargs)


def test_backoff():
    policy = RetryPolicy(random_value=lambda: .5)
    assert [policy.delay(i) for i in range(1, 6)] == [.55, 1.1, 2.2, 4.4, 5]
    assert transient(TimeoutError()) and transient(TransientError())
    assert not transient(ValueError()) and not transient(SyntaxError())


@pytest.mark.asyncio
@pytest.mark.parametrize(("failures", "expected", "status"), [
    (0, 1, "succeeded"), (1, 2, "succeeded"), (2, 3, "succeeded"),
    (3, 3, "failed"), (None, 1, "failed"),
])
async def test_attempts_and_safe_logs(data_dir, raw_submission, failures, expected, status, caplog):
    repo = MemoryRepository()
    runner = ControlledRunner()
    runner.release.set()
    actual = runner.run
    waits = AsyncMock()
    policy = RetryPolicy(sleep=waits, random_value=lambda: 0)
    caplog.set_level(logging.INFO, "school.jobs")
    calls = 0

    async def run(request):
        nonlocal calls
        calls += 1
        if failures is None:
            raise ValueError("private-message")
        if calls <= failures:
            raise TransientError("private-message")
        return await actual(request)

    runner.run = run
    async with JobService(repo, Catalog.load(data_dir), runner=runner, policy=policy) as svc:
        item = (await svc.submit({**raw_submission, "code": "private_code", "text": "private_text"})).submission
        job = await svc.enqueue(item.submission_id, "length", user="student", idempotency_key="private_key")
        await svc.wait_idle()
        assert (await svc.get_job(job.job_id)).status == status
        history = await repo.attempts(job.job_id)
        assert [a.attempt_no for a in history] == list(range(1, expected + 1))
        assert all(a.finished_at and a.duration_ms >= 0 for a in history)
        assert history[-1].status == status
        assert calls == expected and waits.await_count == expected - 1
        stats = await svc.diagnostics((item.assignment_id,))
        assert stats["statuses"][status] == 1 and stats["retries"] == expected - 1
        assert (await svc.diagnostics(("other",)))["jobs"] == 0
    assert "private" not in caplog.text
    records = [json.loads(r.message) for r in caplog.records if r.name == "school.jobs"]
    assert records[-1]["event"] == "finish" and records[-1]["status"] == status
    for rec in records:
        assert rec["correlation_id"] == job.correlation_id and rec["job_id"] == job.job_id
        assert {"attempt_no", "status", "duration_ms", "error_code", "analyzer_version"} <= rec.keys()


@pytest.mark.asyncio
async def test_storage_retry_identifies_affected_job(data_dir, raw_submission, caplog):
    class ReadFailure(MemoryRepository):
        fail_next_read = False

        async def save(self, job, report=None):
            await super().save(job, report)
            if job.submission_id == "second" and job.status == Status.RUNNING:
                self.fail_next_read = True

        async def submission(self, key):
            if key == "second" and self.fail_next_read:
                self.fail_next_read = False
                raise ConnectionError("private-message")
            return await super().submission(key)

    runner = ControlledRunner()
    policy = RetryPolicy(base_delay=0)
    caplog.set_level(logging.WARNING, "school.jobs")
    async with asyncio.timeout(3), JobService(ReadFailure(), Catalog.load(data_dir),
                                              runner=runner, policy=policy) as svc:
        for key in ("first", "second"):
            await svc.submit({**raw_submission, "submission_id": key, "code": "private-code"})
        first = await svc.enqueue("first", "length", user="student", idempotency_key="private-1")
        assert await runner.started.get() == "first"
        second = await svc.enqueue("second", "length", user="student", idempotency_key="private-2")
        assert await runner.started.get() == "second"
        runner.release.set()
        await svc.wait_idle()
        for job in (first, second):
            assert (await svc.get_job(job.job_id)).status == Status.SUCCEEDED
            assert len(await svc.repo.attempts(job.job_id)) == 1

    assert "private" not in caplog.text
    records = [json.loads(r.message) for r in caplog.records if r.name == "school.jobs"]
    retry, = [rec for rec in records if rec["event"] == "storage_retry"]
    assert retry["job_id"] == second.job_id
    assert retry["correlation_id"] == second.correlation_id
    assert retry["analyzer_version"] == second.analyzer_version
    assert retry["error_code"] == "storage_unavailable" and retry["attempt_no"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [True, False])
async def test_interrupt_backoff(data_dir, raw_submission, cancel):
    from school_backend.jobs import Limits

    entered = asyncio.Event()

    async def delay(_):
        entered.set()
        await asyncio.Event().wait()

    runner = ControlledRunner()
    runner.run = AsyncMock(side_effect=TransientError())
    limits = Limits(timeout_seconds=10 if cancel else .1)
    async with asyncio.timeout(3), JobService(MemoryRepository(), Catalog.load(data_dir), limits,
                                              runner, RetryPolicy(sleep=delay)) as svc:
        sid = (await svc.submit(raw_submission)).submission.submission_id
        job = await svc.enqueue(sid, "length", user="student", idempotency_key="first")
        await entered.wait()
        if cancel:
            await svc.cancel(job.job_id)
        await svc.wait_idle()
        assert (await svc.get_job(job.job_id)).status == (Status.CANCELLED if cancel else Status.TIMED_OUT)
        assert runner.run.await_count == 1


@pytest.mark.asyncio
async def test_bad_python_is_a_single_diagnostic(data_dir):
    from dataclasses import asdict

    catalog = Catalog.load(data_dir)
    item = asdict(catalog.groups["squares"][0])
    async with JobService(MemoryRepository(), catalog) as service:
        await service.submit({**item, "code": "def broken("})
        job = await service.enqueue(item["submission_id"], "similarity", user="u", idempotency_key="k")
        await service.wait_idle()
        assert len(await service.repo.attempts(job.job_id)) == 1
        report, = await service.get_reports(job.submission_id)
        assert report.findings[0].kind == "processing_error"
        assert not await service.history(report.report_id)
