from typing import Protocol

from school_reliability.decisions import TeacherDecision
from school_reliability.history import JobAttempt

from school_lab.acceptance import InMemorySubmissionRepository, SubmissionService
from school_lab.models import Acceptance, Submission
from school_lab.reports import AnalysisReport

from .jobs import AnalysisJob, JobError, Status


class Repository(Protocol):
    persistent: bool

    async def report_owner(self, report_id: str) -> Submission: ...
    async def add_decision(self, decision: TeacherDecision) -> None: ...
    async def history(self, report_id: str) -> list[TeacherDecision]: ...

    async def recover(self) -> list[AnalysisJob]: ...
    async def ping(self) -> bool: ...
    async def attempts(self, key: str) -> list[JobAttempt]: ...
    async def record(self, attempt: JobAttempt) -> None: ...
    async def stats(self, assignments: tuple[str, ...]) -> list[tuple[str, float | None, int]]: ...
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

    async def recover(self) -> list[AnalysisJob]:
        return []

    def __init__(self) -> None:
        self._submissions = InMemorySubmissionRepository()
        self._service = SubmissionService(self._submissions)
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}
        self._attempts: dict[str, list[JobAttempt]] = {}
        self._decisions: dict[str, TeacherDecision] = {}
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
        if self._jobs.get(job.job_id) == job:
            return
        if key in self._keys or job.job_id in self._jobs:
            raise JobError("conflict", "Повтор идентификатора")
        self._jobs[job.job_id] = job
        self._keys[key] = job.job_id

    async def save(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None:
        if (job.status == Status.SUCCEEDED) != (report is not None):
            raise ValueError("Успешное завершение требует отчёта")
        current = await self.job(job.job_id)
        if current == job and self._reports.get(job.job_id) == report:
            return
        if current.status not in (Status.RUNNING, Status.QUEUED) or current.status == job.status:
            raise JobError("conflict", "Состояние задания уже изменилось")
        if job.status == Status.RUNNING and job.started_at and job.deadline_at:
            await self.record(JobAttempt(job.job_id, 1, job.started_at))
        else:
            history = self._attempts.get(job.job_id, [])
            if history and history[-1].status == "running":
                await self.record(history[-1].finish(job.status, job.error_code, job.finished_at))
        if report is not None:
            self._reports[job.job_id] = report
        self._jobs[job.job_id] = job

    async def reports(self, key: str) -> list[AnalysisReport]:
        await self.submission(key)
        return [r for r in self._reports.values() if r.submission_id == key]

    async def report_owner(self, report_id: str) -> Submission:
        for report in self._reports.values():
            if report.report_id == report_id:
                return await self.submission(report.submission_id)
        raise JobError("not_found", "Отчёт не найден")

    async def add_decision(self, decision: TeacherDecision) -> None:
        await self.report_owner(decision.report_id)
        self._decisions.setdefault(decision.decision_id, decision)

    async def history(self, report_id: str) -> list[TeacherDecision]:
        return sorted((d for d in self._decisions.values() if d.report_id == report_id),
                      key=lambda d: (d.created_at, d.decision_id))

    async def ping(self) -> bool:
        return True

    async def attempts(self, key: str) -> list[JobAttempt]:
        return self._attempts.get(key, []).copy()

    async def record(self, attempt: JobAttempt) -> None:
        history = self._attempts.setdefault(attempt.job_id, [])
        if history and history[-1] == attempt:
            return
        if attempt.status == "running" and attempt.attempt_no == len(history) + 1:
            history.append(attempt)
        elif (history and history[-1].status == "running" and attempt.status != "running"
              and attempt.attempt_no == len(history)):
            history[-1] = attempt
        else:
            raise JobError("conflict", "Состояние попытки уже изменилось")

    async def stats(self, assignments: tuple[str, ...]) -> list[tuple[str, float | None, int]]:
        rows = []
        for job in self._jobs.values():
            if (await self.submission(job.submission_id)).assignment_id in assignments:
                rows.append(stat_row(job, len(self._attempts.get(job.job_id, []))))
        return rows


def stat_row(job: AnalysisJob, count: int) -> tuple[str, float | None, int]:
    ms = None
    if job.finished_at and job.started_at:
        ms = (job.finished_at - job.started_at).total_seconds() * 1000
    return job.status.value, ms, count
