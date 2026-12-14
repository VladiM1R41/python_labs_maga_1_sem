from dataclasses import asdict

import sqlalchemy as sa
from pydantic import TypeAdapter
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from school_lab.errors import SubmissionError
from school_lab.hashing import submission_hash
from school_lab.models import Acceptance, Submission
from school_lab.reports import AnalysisReport
from school_lab.validation import parse_submission

from .jobs import AnalysisJob, JobError, Status, interrupted
from .tables import jobs, reports, submissions

_report = TypeAdapter(AnalysisReport)


def _job(row: sa.RowMapping) -> AnalysisJob:
    return AnalysisJob(**{**row, "status": Status(row["status"])})


class PostgresRepository:
    persistent = True

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def accept(self, submission: Submission) -> Acceptance:
        key = submission.submission_id
        digest = submission_hash(submission)
        statement = insert(submissions).values(
            submission_id=key, submission_hash=digest, payload=asdict(submission),
        ).on_conflict_do_nothing().returning(submissions.c.submission_id)
        async with self.sessions.begin() as session:
            if await session.scalar(statement) is not None:
                return Acceptance("accepted", submission, digest)
            row = (await session.execute(
                sa.select(submissions).where(submissions.c.submission_id == key)
            )).one()
            if row.submission_hash != digest:
                raise SubmissionError("conflict", "submission_id", "Для новой версии требуется новый ID")
            return Acceptance("duplicate", parse_submission(row.payload), digest)

    async def submission(self, key: str) -> Submission:
        async with self.sessions() as session:
            payload = await session.scalar(sa.select(submissions.c.payload).where(
                submissions.c.submission_id == key))
            if payload is None:
                raise JobError("not_found", "Сдача не найдена")
            return parse_submission(payload)

    async def job(self, job_id: str) -> AnalysisJob:
        async with self.sessions() as session:
            row = (await session.execute(sa.select(jobs).where(
                jobs.c.job_id == job_id))).mappings().one_or_none()
            if row is None:
                raise JobError("not_found", "Задание не найдено")
            return _job(row)

    async def lookup(self, user: str, key: str) -> AnalysisJob | None:
        async with self.sessions() as session:
            row = (await session.execute(sa.select(jobs).where(
                jobs.c.requested_by == user, jobs.c.idempotency_key == key,
            ))).mappings().one_or_none()
            return _job(row) if row is not None else None

    async def next_attempt(self, fingerprint: tuple[str, str, str]) -> int:
        digest, analyzer, config = fingerprint
        async with self.sessions() as session:
            last = await session.scalar(sa.select(sa.func.max(jobs.c.attempt_no)).where(
                jobs.c.submission_hash == digest, jobs.c.analyzer_id == analyzer,
                jobs.c.config_hash == config,
            ))
            return (last or 0) + 1

    async def insert(self, job: AnalysisJob) -> None:
        if job.status != Status.QUEUED:
            raise ValueError("Новая попытка должна ожидать запуска")
        async with self.sessions.begin() as session:
            await session.execute(jobs.insert().values(**asdict(job)))

    @staticmethod
    async def _update(session: AsyncSession, job: AnalysisJob) -> None:
        if job.status == Status.QUEUED:
            raise ValueError("Для постановки новой задачи используйте insert")
        cancelled_before_start = job.status == Status.CANCELLED and job.started_at is None
        previous = Status.QUEUED if job.status == Status.RUNNING or cancelled_before_start else Status.RUNNING
        statement = jobs.update().where(
            jobs.c.job_id == job.job_id, jobs.c.status == previous,
        ).values(status=job.status, started_at=job.started_at, finished_at=job.finished_at,
                 error_code=job.error_code, error_message=job.error_message)
        if await session.scalar(statement.returning(jobs.c.job_id)) is None:
            raise JobError("conflict", "Состояние задания уже изменилось")

    async def save(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None:
        if (job.status == Status.SUCCEEDED) != (report is not None):
            raise ValueError("Успешное завершение требует отчёта")
        # Одна транзакция. При сбое вставки отчёта откатится и смена статуса.
        async with self.sessions.begin() as session:
            await self._update(session, job)
            if report is not None:
                await session.execute(reports.insert().values(
                    report_id=report.report_id, job_id=job.job_id, payload=asdict(report),
                ))

    async def reports(self, key: str) -> list[AnalysisReport]:
        await self.submission(key)
        query = sa.select(reports.c.payload).select_from(reports.join(jobs)).where(
            jobs.c.submission_id == key,
        ).order_by(jobs.c.created_at, jobs.c.job_id)
        async with self.sessions() as session:
            return [_report.validate_python(row) for row in await session.scalars(query)]

    async def recover(self) -> list[str]:
        """При старте единственного исполнителя восстанавливаем очередь в исходном порядке."""
        async with self.sessions.begin() as session:
            active = await session.execute(sa.select(jobs).where(jobs.c.status == Status.RUNNING))
            for row in active.mappings():
                await self._update(session, interrupted(_job(row)))
            waiting = sa.select(jobs.c.job_id).where(jobs.c.status == Status.QUEUED)
            return list(await session.scalars(waiting.order_by(jobs.c.created_at, jobs.c.job_id)))
