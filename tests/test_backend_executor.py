import asyncio
from dataclasses import replace

import pytest

from school_backend.analysis import Catalog
from school_backend.jobs import JobError, Limits, Status
from school_backend.repository import MemoryRepository
from school_backend.runners import ControlledRunner
from school_backend.service import JobService
from school_lab.errors import SubmissionError

pytestmark = pytest.mark.asyncio


@pytest.fixture
def runner():
    return ControlledRunner()


@pytest.fixture
def service(data_dir, runner):
    return JobService(MemoryRepository(), Catalog.load(data_dir), Limits(1, 2, 5), runner)


async def queue(service, raw, key):
    await service.submit({**raw, "submission_id": key})
    return await service.enqueue(key, "length", user="one", idempotency_key=key)


async def test_twenty_jobs_limit_three(data_dir, raw_submission, runner):
    service = JobService(MemoryRepository(), Catalog.load(data_dir), Limits(3, 20, 5), runner)
    async with asyncio.timeout(10), service:
        jobs = [await queue(service, raw_submission, str(i)) for i in range(20)]
        assert [await runner.started.get() for _ in range(3)] == ["0", "1", "2"]
        assert runner.active == 3 and runner.started.empty()
        runner.release.set()
        await service.wait_idle()
        assert runner.peak == 3 and runner.active == 0
        for job in jobs:
            assert (await service.get_job(job.job_id)).status == Status.SUCCEEDED
            assert len(await service.get_reports(job.submission_id)) == 1


async def test_queue_full_cancel_queued_and_fifo(service, runner, raw_submission):
    async with asyncio.timeout(10), service:
        await queue(service, raw_submission, "running")
        assert await runner.started.get() == "running"
        second = await queue(service, raw_submission, "second")
        third = await queue(service, raw_submission, "third")
        with pytest.raises(JobError) as error:
            await queue(service, raw_submission, "fourth")
        assert error.value.code == "queue_full"
        assert (await service.repo.submission("fourth")).code == raw_submission["code"]
        assert await queue(service, raw_submission, "third") == third
        assert (await service.cancel(second.job_id)).status == Status.CANCELLED
        assert (await queue(service, raw_submission, "fourth")).attempt_no == 1
        runner.release.set()
        await service.wait_idle()
        assert [runner.started.get_nowait() for _ in range(2)] == ["third", "fourth"]
        assert runner.started.empty() and not await service.get_reports("second")


async def test_cancel_running_twice(service, runner, raw_submission):
    async with asyncio.timeout(10), service:
        job = await queue(service, raw_submission, "one")
        await runner.started.get()
        assert (await service.get_job(job.job_id)).status == Status.RUNNING
        results = await asyncio.gather(service.cancel(job.job_id), service.cancel(job.job_id))
        assert all(j.status == Status.CANCELLED for j in results)
        assert not runner.active
        runner.release.set()
        await service.wait_idle()
        assert not await service.get_reports(job.submission_id)


async def test_timeout_and_worker_reuse(data_dir, runner, raw_submission):
    service = JobService(MemoryRepository(), Catalog.load(data_dir), Limits(1, 1, .1), runner)
    async with asyncio.timeout(5), service:
        job = await queue(service, raw_submission, "slow")
        await runner.started.get()
        await service.wait_idle()
        expired = await service.get_job(job.job_id)
        assert expired.status == Status.TIMED_OUT and expired.error_code == "timeout"
        assert runner.active == 0 and not await service.get_reports("slow")
        runner.release.set()
        next_job = await queue(service, raw_submission, "next")
        await service.wait_idle()
        assert (await service.get_job(next_job.job_id)).status == Status.SUCCEEDED
        with pytest.raises(JobError, match="завершено"):
            await service.cancel(next_job.job_id)


async def test_collect_errors_and_retry(service, runner, raw_submission):
    runner.fail.add("bad")
    runner.release.set()
    async with asyncio.timeout(5), service:
        failed = await queue(service, raw_submission, "bad")
        success = await queue(service, raw_submission, "good")
        await service.wait_idle()
        old = await queue(service, raw_submission, "bad")
        assert old.job_id == failed.job_id and old.status == Status.FAILED
        assert old.error_code == "analysis_failed"
        assert (await service.get_job(success.job_id)).status == Status.SUCCEEDED
        with pytest.raises(JobError) as exc:
            await service.enqueue("good", "length", user="one", idempotency_key="bad")
        assert exc.value.code == "conflict"
        runner.fail.clear()
        retry = await service.enqueue("bad", "length", user="one", idempotency_key="again")
        assert retry.attempt_no == 2 and retry.job_id != old.job_id
        await service.wait_idle()
        assert await service.get_job(old.job_id) == old
        assert len(await service.get_reports("bad")) == 1


async def test_shutdown_stops_everything(service, runner, raw_submission):
    async with asyncio.timeout(5):
        async with service:
            active = await queue(service, raw_submission, "a")
            await runner.started.get()
            waiting = await queue(service, raw_submission, "b")
        assert not runner.active
        for job in (active, waiting):
            assert (await service.get_job(job.job_id)).status == Status.CANCELLED
        with pytest.raises(JobError) as exc:
            await service.enqueue("a", "length", user="one", idempotency_key="closed")
        assert exc.value.code == "closed"


async def test_validation_duplicate_conflict_and_unknown(service, raw_submission):
    async with service:
        assert (await service.submit(raw_submission)).status == "accepted"
        assert (await service.submit(raw_submission)).status == "duplicate"
        with pytest.raises(SubmissionError):
            await service.submit({**raw_submission, "code": "changed"})
        with pytest.raises(JobError):
            await service.enqueue("missing", "length", user="one", idempotency_key="missing")
        with pytest.raises(JobError):
            await service.enqueue(raw_submission["submission_id"], "unknown",
                                  user="one", idempotency_key="unknown")
        with pytest.raises(JobError):
            await service.get_job("missing")


async def test_report_for_different_submission_rejected(service, runner, raw_submission, monkeypatch):
    original = runner.run
    runner.release.set()

    async def wrong(request):
        return replace(await original(request), submission_id="other")

    monkeypatch.setattr(runner, "run", wrong)
    async with asyncio.timeout(5), service:
        job = await queue(service, raw_submission, "test")
        await service.wait_idle()
        assert (await service.get_job(job.job_id)).status == Status.FAILED
        assert not await service.get_reports("test")


async def test_late_result_does_not_replace_cancellation(service, runner, raw_submission, monkeypatch):
    original = runner.run
    ready = asyncio.Event()
    release = asyncio.Event()
    runner.release.set()

    async def late(request):
        result = await original(request)
        ready.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            # Имитация стороннего адаптера, успевшего вычислить результат.
            return result
        return result

    monkeypatch.setattr(runner, "run", late)
    async with asyncio.timeout(5), service:
        job = await queue(service, raw_submission, "late")
        await ready.wait()
        assert (await service.cancel(job.job_id)).status == Status.CANCELLED
        assert not await service.get_reports("late")


@pytest.mark.parametrize("failure", ["read", "before_running", "after_running", "after_success", "failed"])
async def test_storage_glitch_does_not_lose_jobs(service, runner, raw_submission, monkeypatch, failure):
    read = service.repo.job
    save = service.repo.save
    injected = False

    async def read_once(key):
        nonlocal injected
        if failure == "read" and not injected:
            injected = True
            raise ConnectionError
        return await read(key)

    async def write_once(job, report=None):
        nonlocal injected
        if not injected and ((failure == "before_running" and job.status == Status.RUNNING)
                             or (failure == "failed" and job.status == Status.FAILED)):
            injected = True
            raise ConnectionError
        await save(job, report)
        if not injected and ((failure == "after_running" and job.status == Status.RUNNING)
                             or (failure == "after_success" and job.status == Status.SUCCEEDED)):
            injected = True
            raise ConnectionError

    monkeypatch.setattr(service.repo, "job", read_once)
    monkeypatch.setattr(service.repo, "save", write_once)
    if failure == "failed":
        runner.fail.add("first")
    runner.release.set()
    async with asyncio.timeout(5), service:
        first = await queue(service, raw_submission, "first")
        second = await queue(service, raw_submission, "second")
        await service.wait_idle()
        assert injected
        assert [runner.started.get_nowait() for _ in range(2)] == ["first", "second"]
        assert runner.started.empty()
        expected = Status.FAILED if failure == "failed" else Status.SUCCEEDED
        assert (await service.get_job(first.job_id)).status == expected
        assert len(await service.get_reports("first")) == (0 if failure == "failed" else 1)
        assert (await service.get_job(second.job_id)).status == Status.SUCCEEDED
        assert len(await service.get_reports("second")) == 1


async def test_repeated_storage_failure_is_visible(service, raw_submission, monkeypatch):
    save = service.repo.save

    async def unavailable(job, report=None):
        if job.status == Status.RUNNING:
            raise ConnectionError
        await save(job, report)

    monkeypatch.setattr(service.repo, "save", unavailable)
    async with asyncio.timeout(5), service:
        await queue(service, raw_submission, "first")
        with pytest.raises(JobError, match="хранилища"):
            await service.wait_idle()
        with pytest.raises(JobError) as error:
            await queue(service, raw_submission, "second")
        assert error.value.code == "closed"
