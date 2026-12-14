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

from school_reliability.decisions import TeacherDecision
from school_reliability.history import JobAttempt

from .jobs import AnalysisJob, JobError, Status
from .tables import attempts, decisions, jobs, reports, submissions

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
            inserted = await session.scalar(insert(jobs).values(**asdict(job))
                                            .on_conflict_do_nothing().returning(jobs.c.job_id))
            if inserted is None:
                saved = (await session.execute(sa.select(jobs).where(
                    jobs.c.job_id == job.job_id))).mappings().one_or_none()
                if saved is None or _job(saved) != job:
                    raise JobError("conflict", "Повтор идентификатора")

    @staticmethod
    async def _update(session: AsyncSession, job: AnalysisJob) -> None:
        if job.status == Status.QUEUED:
            raise ValueError("Для постановки новой задачи используйте insert")
        cancelled_before_start = job.status == Status.CANCELLED and job.started_at is None
        previous = Status.QUEUED if job.status == Status.RUNNING or cancelled_before_start else Status.RUNNING
        statement = jobs.update().where(
            jobs.c.job_id == job.job_id, jobs.c.status == previous,
        ).values(status=job.status, started_at=job.started_at, finished_at=job.finished_at,
                 error_code=job.error_code, error_message=job.error_message, deadline_at=job.deadline_at)
        if await session.scalar(statement.returning(jobs.c.job_id)) is None:
            raise JobError("conflict", "Состояние задания уже изменилось")

    async def save(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None:
        if (job.status == Status.SUCCEEDED) != (report is not None):
            raise ValueError("Успешное завершение требует отчёта")
        # Одна транзакция. При сбое вставки отчёта откатится и смена статуса.
        async with self.sessions.begin() as session:
            stored = (await session.execute(sa.select(jobs).where(
                jobs.c.job_id == job.job_id).with_for_update())).mappings().one()
            if _job(stored) == job:
                if report is None:
                    return
                payload = await session.scalar(sa.select(reports.c.payload).where(
                    reports.c.job_id == job.job_id))
                if payload is not None and _report.validate_python(payload) == report:
                    return
                raise JobError("conflict", "У задания уже есть другой отчёт")
            await self._update(session, job)
            if job.status == Status.RUNNING and job.started_at and job.deadline_at:
                first = JobAttempt(job.job_id, 1, job.started_at)
                await session.execute(attempts.insert().values(**asdict(first)))
            elif job.status != Status.RUNNING:
                row = (await session.execute(sa.select(attempts).where(
                    attempts.c.job_id == job.job_id, attempts.c.status == "running"
                ))).mappings().one_or_none()
                if row is not None:
                    final = JobAttempt(**row).finish(job.status, job.error_code, job.finished_at)
                    await self._record(session, final)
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

    async def recover(self) -> list[AnalysisJob]:
        query = sa.select(jobs).where(jobs.c.status.in_([Status.RUNNING, Status.QUEUED]))
        async with self.sessions() as session:
            rows = await session.execute(query.order_by(jobs.c.created_at, jobs.c.job_id))
            return [_job(row) for row in rows.mappings()]

    async def ping(self) -> bool:
        async with self.sessions() as session:
            return await session.scalar(sa.select(1)) == 1

    async def attempts(self, key: str) -> list[JobAttempt]:
        query = sa.select(attempts).where(attempts.c.job_id == key).order_by(attempts.c.attempt_no)
        async with self.sessions() as session:
            return [JobAttempt(**r) for r in (await session.execute(query)).mappings()]

    @staticmethod
    async def _record(session: AsyncSession, attempt: JobAttempt) -> None:
        key = sa.and_(attempts.c.job_id == attempt.job_id, attempts.c.attempt_no == attempt.attempt_no)
        values = asdict(attempt)
        if attempt.status == "running":
            statement = insert(attempts).values(**values).on_conflict_do_nothing()
        else:
            statement = attempts.update().where(key, attempts.c.status == "running").values(**values)
        if await session.scalar(statement.returning(attempts.c.attempt_no)) is None:
            row = (await session.execute(sa.select(attempts).where(key))).mappings().one_or_none()
            if row is None or JobAttempt(**row) != attempt:
                raise JobError("conflict", "Состояние попытки уже изменилось")

    async def record(self, attempt: JobAttempt) -> None:
        async with self.sessions.begin() as session:
            await self._record(session, attempt)

    async def stats(self, assignments: tuple[str, ...]) -> list[tuple[str, float | None, int]]:
        count = sa.select(sa.func.count()).where(attempts.c.job_id == jobs.c.job_id).scalar_subquery()
        ms = sa.extract("epoch", jobs.c.finished_at - jobs.c.started_at) * 1000
        query = sa.select(jobs.c.status, ms, count).select_from(jobs.join(submissions)).where(
            submissions.c.payload["assignment_id"].astext.in_(assignments))
        async with self.sessions() as session:
            return [(s, float(t) if t is not None else None, n) for s, t, n in await session.execute(query)]

    async def report_owner(self, report_id: str) -> Submission:
        query = sa.select(jobs.c.submission_id).select_from(reports.join(jobs)).where(
            reports.c.report_id == report_id)
        async with self.sessions() as session:
            key = await session.scalar(query)
        if key is None:
            raise JobError("not_found", "Отчёт не найден")
        return await self.submission(key)

    async def add_decision(self, decision: TeacherDecision) -> None:
        async with self.sessions.begin() as session:
            await session.execute(insert(decisions).values(**asdict(decision)).on_conflict_do_nothing(
                index_elements=[decisions.c.decision_id]))

    async def history(self, report_id: str) -> list[TeacherDecision]:
        query = sa.select(decisions).where(decisions.c.report_id == report_id).order_by(
            decisions.c.created_at, decisions.c.decision_id)
        async with self.sessions() as session:
            return [TeacherDecision(**row) for row in (await session.execute(query)).mappings()]
