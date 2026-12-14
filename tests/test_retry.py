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
