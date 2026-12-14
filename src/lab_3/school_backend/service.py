import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Self

from school_reliability.decisions import TeacherDecision
from school_reliability.diagnostics import event, summary
from school_reliability.history import JobAttempt
from school_reliability.retry import RetryPolicy, transient

from school_lab.hashing import submission_hash
from school_lab.models import Acceptance, Submission
from school_lab.reports import AnalysisReport, validate_report
from school_lab.validation import parse_submission

from .analysis import Catalog
from .jobs import AnalysisJob, JobError, Limits, Status, interrupted
from .repository import Repository
from .runners import ProcessRunner, Runner


class JobService:
    def __init__(self, repository: Repository, catalog: Catalog, limits: Limits = Limits(),
                 runner: Runner | None = None, policy: RetryPolicy = RetryPolicy()) -> None:
        self.policy = policy
        self._closing = False
        self._resuming: list[str] = []
        self.repo = repository
        self.catalog = catalog
        self.limits = limits
        self.runner = runner if runner is not None else ProcessRunner()
        self._queue = asyncio.Queue[str](maxsize=limits.queue_limit)
        self._changed = asyncio.Condition()
        self._workers: list[asyncio.Task[None]] = []
        self._active: dict[str, asyncio.Task[AnalysisReport]] = {}
        self._open = False
        self._storage_failed = False

    async def __aenter__(self) -> Self:
        if self._workers:
            raise RuntimeError("Исполнитель уже запущен")
        self._storage_failed = self._closing = False
        active = []
        waiting = []
        try:
            for job in await self._db(self.repo.recover):
                if job.status == Status.QUEUED:
                    waiting.append(job.job_id)
                elif await self._resume(job):
                    active.append(job.job_id)
        except JobError as exc:
            if exc.code != "unavailable":
                raise
            self._storage_failed = True
            event("startup", status="unavailable", error="storage_unavailable")
            return self
        if len(waiting) > self.limits.queue_limit or len(active) > self.limits.concurrency_limit:
            raise RuntimeError("Лимиты меньше числа сохранённых задач")
        self._resuming = active
        for key in waiting:
            self._queue.put_nowait(key)
        self._open = True
        self._workers = [asyncio.create_task(self._worker(), name=f"analysis-{i}")
                         for i in range(self.limits.concurrency_limit)]
        return self

    async def _db(self, operation, job: AnalysisJob | None = None, *, job_id: str | None = None):
        def retry(number: int) -> None:
            event("storage_retry", job, job_id=job_id, status="retrying",
                  error="storage_unavailable", number=number)
        try:
            return await self.policy.call(operation, retry)
        except Exception as exc:
            if not transient(exc):
                raise
            raise JobError("unavailable", "Хранилище недоступно") from None

    async def _resume(self, job: AnalysisJob) -> bool:
        history = await self._db(lambda: self.repo.attempts(job.job_id), job)
        if not history or not job.deadline_at:
            await self._save_outcome(interrupted(job))
            return False
        last = history[-1]
        if last.status == "running":
            last = last.finish("failed", "interrupted")
            await self._db(lambda: self.repo.record(last), job)
        event("recovery", job, number=last.attempt_no, status=last.status,
              error=last.error_code, ms=last.duration_ms)
        if job.deadline_at <= datetime.now(UTC):
            await self._save_outcome(job.transition(Status.TIMED_OUT, JobError("timeout", "Время истекло")))
        elif last.attempt_no >= self.policy.max_attempts:
            await self._save_outcome(interrupted(job))
        else:
            return True
        return False

    async def ready(self) -> bool:
        if not self._open or any(t.done() for t in self._workers):
            return False
        try:
            async with asyncio.timeout(1):
                return await self.repo.ping()
        except Exception:
            return False

    async def diagnostics(self, assignments: tuple[str, ...]) -> dict:
        return summary(await self._db(lambda: self.repo.stats(assignments)), list(Status))

    async def __aexit__(self, exc_type: type[BaseException] | None,
                        exc: BaseException | None, tb: TracebackType | None) -> None:
        await self.close()

    async def submit(self, payload: object) -> Acceptance:
        if self._storage_failed:
            raise JobError("closed", "Приём заданий остановлен")
        item = parse_submission(payload)
        if item.assignment_id not in self.catalog.assignments:
            raise JobError("invalid_request", "Неизвестное учебное задание")
        return await self._db(lambda: self.repo.accept(item))

    async def enqueue(self, submission_id: str, analyzer_id: str, *,
                      user: str, idempotency_key: str) -> AnalysisJob:
        if not user.strip() or not idempotency_key.strip():
            raise JobError("invalid_request", "Нужны пользователь и ключ идемпотентности")
        item = await self.get_submission(submission_id)
        request = self.catalog.prepare(item, analyzer_id)
        fingerprint = submission_hash(item), analyzer_id, request.context.config_hash
        async with self._changed:
            if not self._open:
                raise JobError("closed", "Приём заданий остановлен")
            existing = await self._db(lambda: self.repo.lookup(user, idempotency_key))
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
                attempt_no=await self._db(lambda: self.repo.next_attempt(fingerprint)),
                config_snapshot=self.catalog.snapshot(request),
            )
            try:
                await self._db(lambda: self.repo.insert(job), job)
            except JobError as exc:
                if exc.code == "unavailable":
                    self._stop_on_storage_error(job.job_id, job)
                raise
            event("enqueue", job, status="queued")
            self._queue.put_nowait(job.job_id)
            self._changed.notify_all()
            return job

    async def get_submission(self, submission_id: str) -> Submission:
        return await self._db(lambda: self.repo.submission(submission_id))

    async def get_job(self, job_id: str) -> AnalysisJob:
        return await self._db(lambda: self.repo.job(job_id))

    async def get_reports(self, submission_id: str) -> list[AnalysisReport]:
        return await self._db(lambda: self.repo.reports(submission_id))

    async def report_owner(self, report_id: str) -> Submission:
        return await self._db(lambda: self.repo.report_owner(report_id))

    async def decide(self, decision: TeacherDecision) -> None:
        await self._db(lambda: self.repo.add_decision(decision))

    async def history(self, report_id: str) -> list[TeacherDecision]:
        return await self._db(lambda: self.repo.history(report_id))

    async def wait_idle(self) -> None:
        async with self._changed:
            await self._changed.wait_for(
                lambda: self._storage_failed or (self._queue.empty() and not self._resuming and not self._active)
            )
            if self._storage_failed:
                raise JobError("closed", "Ошибка хранилища. Требуется перезапуск исполнителя")

    def _remove_waiting(self, job_id: str) -> None:
        # Извлечение и возврат под общей блокировкой сохраняют FIFO без доступа к Queue._queue.
        for _ in range(self._queue.qsize()):
            current = self._queue.get_nowait()
            if current != job_id:
                self._queue.put_nowait(current)
            self._queue.task_done()

    async def cancel(self, job_id: str) -> AnalysisJob:
        async with self._changed:
            job = await self.get_job(job_id)
            if job.status == Status.QUEUED:
                cancelled = job.transition(Status.CANCELLED)
                await self._db(lambda: self.repo.save(cancelled), job)
                event("cancel", job, status="cancelled")
                self._remove_waiting(job_id)
                self._changed.notify_all()
                return cancelled
            if job.status == Status.CANCELLED:
                self._remove_waiting(job_id)
                self._changed.notify_all()
                return job
            if job.status == Status.RUNNING:
                if job_id not in self._active:
                    raise JobError("closed", "Задание ожидает восстановления исполнителя")
                task = self._active[job_id]
                if not task.cancelling():
                    task.cancel()
                await self._changed.wait_for(lambda: job_id not in self._active)
                job = await self._db(lambda: self.repo.job(job_id), job)
            if job.status != Status.CANCELLED:
                raise JobError("conflict", "Задание уже завершено")
            return job

    async def _run(self, job: AnalysisJob) -> AnalysisReport:
        assert job.deadline_at is not None
        remaining = (job.deadline_at - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise TimeoutError
        async with asyncio.timeout(remaining) as deadline:
            submission = await self._db(lambda: self.repo.submission(job.submission_id), job)
            request = self.catalog.prepare(submission, job.analyzer_id)
            if (request.context.config_hash != job.config_hash
                    or submission_hash(submission) != job.submission_hash):
                raise JobError("input_changed", "Данные анализа изменились")
            history = await self._db(lambda: self.repo.attempts(job.job_id), job)
            attempt = history[-1]
            while True:
                if attempt.status != "running":
                    attempt = JobAttempt(job.job_id, attempt.attempt_no + 1)
                    await self._db(lambda: self.repo.record(attempt), job)
                number = attempt.attempt_no
                event("start", job, status="running", number=number)
                try:
                    report = await self.runner.run(request)
                except Exception as exc:
                    if not transient(exc):
                        raise
                    if number >= self.policy.max_attempts:
                        raise JobError("retry_exhausted", "Лимит попыток исчерпан") from None
                    attempt = attempt.finish("failed", "temporary_failure")
                    await self._db(lambda: self.repo.record(attempt), job)
                    event("retry", job, status="failed", number=number,
                          error=attempt.error_code, ms=attempt.duration_ms)
                    await self.policy.sleep(self.policy.delay(number))
                    continue
                if deadline.expired():
                    raise TimeoutError
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise asyncio.CancelledError
                validate_report(report, submission, request.context)
                if (report.analyzer_id, report.analyzer_version) != (job.analyzer_id, job.analyzer_version):
                    raise JobError("invalid_report", "Отчёт не соответствует заданию")
                return report

    async def _start(self, key: str) -> AnalysisJob | None:
        job = await self._db(lambda: self.repo.job(key), job_id=key)
        if job.status == Status.RUNNING:
            return job
        if job.status != Status.QUEUED:
            return None
        job = job.transition(Status.RUNNING)
        assert job.started_at
        job = replace(job, deadline_at=job.started_at + timedelta(seconds=self.limits.timeout_seconds))
        await self._db(lambda: self.repo.save(job), job)
        return job

    def _stop_on_storage_error(self, key: str, job: AnalysisJob | None = None) -> None:
        event("executor_stopped", job, status="unavailable", error="storage_unconfirmed", job_id=key)
        self._storage_failed = True
        self._open = False
        self._changed.notify_all()

    async def _finish(self, job: AnalysisJob, task: asyncio.Task[AnalysisReport]) -> None:
        # Отмену дочерней задачи переводим в статус. Отмена самого worker распространяется.
        if task.cancelled():
            if self._closing and self.repo.persistent:
                outcome = interrupted(job)
            else:
                outcome = job.transition(Status.CANCELLED)
            await self._save_outcome(outcome)
            return
        try:
            report = task.result()
        except TimeoutError:
            error = JobError("timeout", "Время выполнения истекло")
            await self._save_outcome(job.transition(Status.TIMED_OUT, error))
        except Exception as exc:
            known = {"unavailable", "input_changed", "retry_exhausted", "invalid_report"}
            error = (exc if isinstance(exc, JobError) and exc.code in known
                     else JobError("analysis_failed", "Ошибка анализа"))
            await self._save_outcome(job.transition(Status.FAILED, error))
        else:
            await self._save_outcome(job.transition(Status.SUCCEEDED), report)

    async def _save_outcome(self, outcome: AnalysisJob, report: AnalysisReport | None = None) -> None:
        try:
            await self._db(lambda: self.repo.save(outcome, report), outcome)
        except Exception as exc:
            # При неизвестном результате commit сначала читаем сохранённое состояние.
            current = await self._db(lambda: self.repo.job(outcome.job_id), outcome)
            if current.status != Status.RUNNING:
                if current.status != outcome.status or isinstance(exc, JobError) and exc.code == "conflict":
                    raise
                outcome = current
            elif report is not None and not isinstance(exc, JobError):
                error = JobError("report_save_failed", "Не удалось сохранить результат анализа")
                outcome = current.transition(Status.FAILED, error)
                await self._db(lambda: self.repo.save(outcome), outcome)
            else:
                raise
        history = await self._db(lambda: self.repo.attempts(outcome.job_id), outcome)
        last = history[-1] if history else None
        event("finish", outcome, status=outcome.status, number=last.attempt_no if last else None,
              ms=last.duration_ms if last else None, error=outcome.error_code)

    async def _worker(self) -> None:
        while True:
            async with self._changed:
                await self._changed.wait_for(lambda: not self._open or self._resuming or not self._queue.empty())
                if not self._open:
                    return
                resuming = bool(self._resuming)
                key = self._resuming.pop(0) if resuming else self._queue.get_nowait()
                try:
                    job = await self._start(key)
                except Exception:
                    if not resuming:
                        self._queue.task_done()
                    self._stop_on_storage_error(key)
                    return
                if job is None:
                    if not resuming:
                        self._queue.task_done()
                    self._changed.notify_all()
                    continue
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
                    except Exception:
                        self._stop_on_storage_error(key, job)
                    finally:
                        del self._active[key]
                        if not resuming:
                            self._queue.task_done()
                        self._changed.notify_all()

    async def close(self) -> None:
        async with self._changed:
            self._closing = True
            self._open = False
            while not self._queue.empty():
                key = self._queue.get_nowait()
                if not self.repo.persistent:
                    job = await self.repo.job(key)
                    await self.repo.save(job.transition(Status.CANCELLED))
                self._queue.task_done()
            for task in self._active.values():
                if not task.cancelling():
                    task.cancel()
            self._changed.notify_all()
        await asyncio.gather(*self._workers)
        self._workers.clear()
