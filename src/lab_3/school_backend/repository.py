from typing import Protocol

from school_lab.acceptance import InMemorySubmissionRepository, SubmissionService
from school_lab.models import Acceptance, Submission
from school_lab.reports import AnalysisReport

from .jobs import AnalysisJob, JobError, Status


class Repository(Protocol):
    persistent: bool

    async def recover(self) -> list[str]: ...
    async def accept(self, submission: Submission) -> Acceptance: ...
    async def submission(self, key: str) -> Submission: ...
    async def job(self, job_id: str) -> AnalysisJob: ...
    async def lookup(self, user: str, key: str) -> AnalysisJob | None: ...
    async def next_attempt(self, fingerprint: tuple[str, str, str]) -> int: ...
    async def insert(self, job: AnalysisJob) -> None: ...
    async def save(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None: ...
    async def reports(self, key: str) -> list[AnalysisReport]: ...


class MemoryRepository:
    persistent = False

    async def recover(self) -> list[str]:
        return []

    def __init__(self) -> None:
        self._submissions = InMemorySubmissionRepository()
        self._service = SubmissionService(self._submissions)
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}
        self._keys: dict[tuple[str, str], str] = {}

    async def accept(self, submission: Submission) -> Acceptance:
        return self._service.accept(submission)

    async def submission(self, key: str) -> Submission:
        record = self._submissions.get(key)
        if record is None:
            raise JobError("not_found", "Сдача не найдена")
        return record

    async def job(self, job_id: str) -> AnalysisJob:
        if job_id not in self._jobs:
            raise JobError("not_found", "Задание не найдено")
        return self._jobs[job_id]

    async def lookup(self, user: str, key: str) -> AnalysisJob | None:
        job_id = self._keys.get((user, key))
        return self._jobs.get(job_id) if job_id else None

    async def next_attempt(self, fingerprint: tuple[str, str, str]) -> int:
        return 1 + sum(j.fingerprint == fingerprint for j in self._jobs.values())

    async def insert(self, job: AnalysisJob) -> None:
        key = job.requested_by, job.idempotency_key
        if key in self._keys or job.job_id in self._jobs:
            raise JobError("conflict", "Повтор идентификатора")
        self._jobs[job.job_id] = job
        self._keys[key] = job.job_id

    async def save(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None:
        if (job.status == Status.SUCCEEDED) != (report is not None):
            raise ValueError("Успешное завершение требует отчёта")
        if report is not None:
            self._reports[job.job_id] = report
        self._jobs[job.job_id] = job

    async def reports(self, key: str) -> list[AnalysisReport]:
        await self.submission(key)
        return [r for r in self._reports.values() if r.submission_id == key]
