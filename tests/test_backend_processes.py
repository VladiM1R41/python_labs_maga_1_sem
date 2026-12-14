"""Проверки реальных дочерних процессов, включая очистку при отмене на Windows."""

import asyncio
import sys
from dataclasses import asdict

import pytest

from school_backend.analysis import Catalog
from school_backend.jobs import Limits, Status
from school_backend.repository import MemoryRepository
from school_backend.runners import ProcessRunner
from school_backend.service import JobService

pytestmark = pytest.mark.asyncio


async def test_real_analyzers(data_dir):
    catalog = Catalog.load(data_dir)
    item = catalog.groups["squares"][0]
    runner = ProcessRunner()
    async with asyncio.timeout(30), JobService(MemoryRepository(), catalog, runner=runner) as service:
        await service.submit(asdict(item))
        names = ("length", "template", "similarity")
        jobs = [await service.enqueue(item.submission_id, name, user="one", idempotency_key=name)
                for name in names]
        await service.wait_idle()
        reports = {r.analyzer_id: r for r in await service.get_reports(item.submission_id)}
        assert set(reports) == set(names)
        for job in jobs:
            assert (await service.get_job(job.job_id)).status == Status.SUCCEEDED
            assert reports[job.analyzer_id].config_hash == job.config_hash
        assert reports["similarity"].findings[0].score == 1
        assert not runner.processes


class BusyProcess(ProcessRunner):
    """Дочерний процесс подтверждает запуск и выполняет ограниченную CPU-нагрузку."""

    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.process = None

    async def _spawn(self):
        code = (
            "import time\n"
            "end = time.monotonic() + 10\n"
            "print('ready', flush=True)\n"
            "while time.monotonic() < end: sum(range(10000))\n"
        )
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-c", code,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        assert (await self.process.stdout.readline()).strip() == b"ready"
        self.started.set()
        return self.process


@pytest.mark.parametrize("reason", ["cancel", "timeout", "shutdown"])
async def test_process_termination(data_dir, raw_submission, reason):
    runner = BusyProcess()
    limits = Limits(1, 1, 1 if reason == "timeout" else 15)
    service = JobService(MemoryRepository(), Catalog.load(data_dir), limits, runner)
    async with asyncio.timeout(8):
        async with service:
            item = (await service.submit(raw_submission)).submission
            job = await service.enqueue(item.submission_id, "length", user="one", idempotency_key="k")
            await runner.started.wait()
            assert (await service.get_job(job.job_id)).status == Status.RUNNING
            assert runner.process.returncode is None
            if reason == "cancel":
                await service.cancel(job.job_id)
            if reason == "timeout":
                await service.wait_idle()
        assert runner.process.returncode is not None
        assert not runner.processes and not await service.get_reports(job.submission_id)
        expected = Status.TIMED_OUT if reason == "timeout" else Status.CANCELLED
        assert (await service.get_job(job.job_id)).status == expected


async def test_cancelled_error_propagates(data_dir):
    runner = BusyProcess()
    catalog = Catalog.load(data_dir)
    request = catalog.prepare(catalog.groups["vowels"][0], "length")
    async with asyncio.timeout(8):
        task = asyncio.create_task(runner.run(request))
        await runner.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert runner.process.returncode is not None and not runner.processes


async def test_cancel_during_process_creation(data_dir, monkeypatch):
    runner = ProcessRunner()
    catalog = Catalog.load(data_dir)
    request = catalog.prepare(catalog.groups["vowels"][0], "length")
    original = runner._spawn
    starting = asyncio.Event()
    allow_start = asyncio.Event()
    processes = []

    async def hold_start():
        starting.set()
        await allow_start.wait()
        process = await original()
        processes.append(process)
        return process

    monkeypatch.setattr(runner, "_spawn", hold_start)
    async with asyncio.timeout(10):
        task = asyncio.create_task(runner.run(request))
        await starting.wait()
        task.cancel()
        allow_start.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert processes[0].returncode is not None


async def test_timeout_during_cancellation_waits_for_process(data_dir, monkeypatch):
    runner = ProcessRunner()
    catalog = Catalog.load(data_dir)
    request = catalog.prepare(catalog.groups["squares"][0], "length")
    spawn = runner._spawn
    created = asyncio.Event()
    release = asyncio.Event()
    process = None

    async def delayed_handle():
        nonlocal process
        process = await spawn()
        created.set()
        await release.wait()
        return process

    monkeypatch.setattr(runner, "_spawn", delayed_handle)
    deadline = asyncio.timeout(None)

    async def run():
        async with deadline:
            return await runner.run(request)

    async with asyncio.timeout(10):
        task = asyncio.create_task(run())
        try:
            await created.wait()
            # Сначала пользователь отменяет задание. Затем истекает срок,
            # пока исполнитель ещё ждёт дескриптор уже созданного процесса.
            task.cancel()
            loop = asyncio.get_running_loop()
            deadline.reschedule(loop.time())
            loop.call_soon(release.set)
            with pytest.raises(asyncio.CancelledError):
                await task
            assert deadline.expired()
            assert process.returncode is not None
            assert not runner.processes
        finally:
            release.set()
            if process is not None and process.returncode is None:
                process.kill()
                await process.communicate()
