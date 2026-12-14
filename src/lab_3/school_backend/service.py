"""Один исполнитель на приложение. Блокировка защищает короткие смены состояний."""

import asyncio
from types import TracebackType
from typing import Self

from school_lab.hashing import submission_hash
from school_lab.models import Acceptance
from school_lab.reports import AnalysisReport, validate_report
from school_lab.validation import parse_submission

from .analysis import Catalog
from .jobs import AnalysisJob, JobError, Limits, Status
from .repository import Repository
from .runners import ProcessRunner, Runner


class JobService:
    def __init__(self, repository: Repository, catalog: Catalog, limits: Limits = Limits(),
                 runner: Runner | None = None) -> None:
        self.repo = repository
        self.catalog = catalog
        self.limits = limits
        self.runner = runner if runner is not None else ProcessRunner()
        self._queue = asyncio.Queue[str](maxsize=limits.queue_limit)
        self._changed = asyncio.Condition()
        self._workers: list[asyncio.Task[None]] = []
        self._active: dict[str, asyncio.Task[AnalysisReport]] = {}
        self._open = False

    async def __aenter__(self) -> Self:
        if self._workers:
            raise RuntimeError("Исполнитель уже запущен")
        self._open = True
        self._workers = [asyncio.create_task(self._worker(), name=f"analysis-{i}")
                         for i in range(self.limits.concurrency_limit)]
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None,
                        exc: BaseException | None, tb: TracebackType | None) -> None:
        await self.close()

    async def submit(self, payload: object) -> Acceptance:
        item = parse_submission(payload)
        if item.assignment_id not in self.catalog.assignments:
            raise JobError("invalid_request", "Неизвестное учебное задание")
        return await self.repo.accept(item)

    async def enqueue(self, submission_id: str, analyzer_id: str, *,
                      user: str, idempotency_key: str) -> AnalysisJob:
        if not user.strip() or not idempotency_key.strip():
            raise JobError("invalid_request", "Нужны пользователь и ключ идемпотентности")
        item = await self.repo.submission(submission_id)
        request = self.catalog.prepare(item, analyzer_id)
        fingerprint = submission_hash(item), analyzer_id, request.context.config_hash
        async with self._changed:
            if not self._open:
                raise JobError("closed", "Приём заданий остановлен")
            existing = await self.repo.lookup(user, idempotency_key)
            if existing is not None:
                if existing.fingerprint != fingerprint:
                    raise JobError("conflict", "Ключ использован с другими параметрами")
                return existing
            if self._queue.full():
                raise JobError("queue_full", "Очередь заполнена")
            job = AnalysisJob(
                submission_id=submission_id, submission_hash=fingerprint[0],
                analyzer_id=analyzer_id, analyzer_version=request.analyzer_version,
                config_hash=fingerprint[2], requested_by=user, idempotency_key=idempotency_key,
                attempt_no=await self.repo.next_attempt(fingerprint),
            )
            await self.repo.insert(job)
            self._queue.put_nowait(job.job_id)
            self._changed.notify_all()
            return job

    async def get_job(self, job_id: str) -> AnalysisJob:
        return await self.repo.job(job_id)

    async def get_reports(self, submission_id: str) -> list[AnalysisReport]:
        return await self.repo.reports(submission_id)

    async def wait_idle(self) -> None:
        async with self._changed:
            await self._changed.wait_for(lambda: self._queue.empty() and not self._active)

    def _remove_waiting(self, job_id: str) -> None:
        # Извлечение и возврат под общей блокировкой сохраняют FIFO без доступа к Queue._queue.
        for _ in range(self._queue.qsize()):
            current = self._queue.get_nowait()
            if current != job_id:
                self._queue.put_nowait(current)
            self._queue.task_done()

    async def cancel(self, job_id: str) -> AnalysisJob:
        async with self._changed:
            job = await self.repo.job(job_id)
            if job.status == Status.QUEUED:
                cancelled = job.transition(Status.CANCELLED)
                await self.repo.save(cancelled)
                self._remove_waiting(job_id)
                self._changed.notify_all()
                return cancelled
            if job.status == Status.RUNNING:
                task = self._active[job_id]
                if not task.cancelling():
                    task.cancel()
                await self._changed.wait_for(lambda: job_id not in self._active)
                job = await self.repo.job(job_id)
            if job.status != Status.CANCELLED:
                raise JobError("conflict", "Задание уже завершено")
            return job

    async def _run(self, job: AnalysisJob) -> AnalysisReport:
        async with asyncio.timeout(self.limits.timeout_seconds) as deadline:
            submission = await self.repo.submission(job.submission_id)
            request = self.catalog.prepare(submission, job.analyzer_id)
            if (request.context.config_hash != job.config_hash
                    or submission_hash(submission) != job.submission_hash):
                raise JobError("input_changed", "Данные анализа изменились")
            report = await self.runner.run(request)
            # Даже если внешний адаптер вернул результат уже после запроса отмены.
            if deadline.expired():
                raise TimeoutError
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError
            validate_report(report, submission, request.context)
            if (report.analyzer_id, report.analyzer_version) != (job.analyzer_id, job.analyzer_version):
                raise JobError("invalid_report", "Отчёт не соответствует заданию")
            return report

    async def _finish(self, job: AnalysisJob, task: asyncio.Task[AnalysisReport]) -> None:
        # Отмену дочерней задачи переводим в статус. Отмена самого worker распространяется.
        if task.cancelled():
            await self.repo.save(job.transition(Status.CANCELLED))
            return
        try:
            report = task.result()
        except TimeoutError:
            error = JobError("timeout", "Время выполнения истекло")
            await self.repo.save(job.transition(Status.TIMED_OUT, error))
        except Exception as exc:
            error = exc if isinstance(exc, JobError) else JobError("analysis_failed", "Ошибка анализа")
            await self.repo.save(job.transition(Status.FAILED, error))
        else:
            await self.repo.save(job.transition(Status.SUCCEEDED), report)

    async def _worker(self) -> None:
        while True:
            async with self._changed:
                await self._changed.wait_for(lambda: not self._open or not self._queue.empty())
                if not self._open:
                    return
                key = self._queue.get_nowait()
                job = (await self.repo.job(key)).transition(Status.RUNNING)
                await self.repo.save(job)
                task = asyncio.create_task(self._run(job), name=f"job-{key}")
                self._active[key] = task
            try:
                await asyncio.wait({task})
            finally:
                if not task.done():
                    if not task.cancelling():
                        task.cancel()
                    await asyncio.wait({task})
                async with self._changed:
                    try:
                        await self._finish(job, task)
                    finally:
                        del self._active[key]
                        self._queue.task_done()
                        self._changed.notify_all()

    async def close(self) -> None:
        async with self._changed:
            self._open = False
            while not self._queue.empty():
                job = await self.repo.job(self._queue.get_nowait())
                await self.repo.save(job.transition(Status.CANCELLED))
                self._queue.task_done()
            for task in self._active.values():
                if not task.cancelling():
                    task.cancel()
            self._changed.notify_all()
        await asyncio.gather(*self._workers)
        self._workers.clear()
