from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from uuid import uuid4


class JobError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


TRANSITIONS = {
    Status.QUEUED: {Status.RUNNING, Status.CANCELLED},
    Status.RUNNING: {Status.SUCCEEDED, Status.FAILED, Status.CANCELLED, Status.TIMED_OUT},
}


@dataclass(frozen=True, slots=True)
class Limits:
    concurrency_limit: int = 3
    queue_limit: int = 20
    timeout_seconds: float = 30

    def __post_init__(self) -> None:
        for value in (self.concurrency_limit, self.queue_limit):
            if type(value) is not int or value < 1:
                raise ValueError("Лимиты должны быть положительными целыми числами")
        if (type(self.timeout_seconds) not in (int, float)
                or not isfinite(self.timeout_seconds) or self.timeout_seconds <= 0):
            raise ValueError("Тайм-аут должен быть положительным и конечным")


@dataclass(frozen=True, slots=True)
class AnalysisJob:
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    requested_by: str
    idempotency_key: str
    attempt_no: int
    job_id: str = field(default_factory=lambda: str(uuid4()))
    status: Status = Status.QUEUED
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None
    correlation_id: str | None = field(default_factory=lambda: str(uuid4()))
    deadline_at: datetime | None = None
    config_snapshot: dict[str, object] = field(default_factory=dict, hash=False, repr=False)

    @property
    def fingerprint(self) -> tuple[str, str, str]:
        return self.submission_hash, self.analyzer_id, self.config_hash

    def transition(self, status: Status, error: JobError | None = None) -> "AnalysisJob":
        if status not in TRANSITIONS.get(self.status, ()):
            raise JobError("conflict", "Недопустимый переход состояния задания")
        if (status in (Status.FAILED, Status.TIMED_OUT)) != (error is not None):
            raise ValueError("Статус и наличие ошибки не согласованы")
        now = datetime.now(UTC)
        if status == Status.RUNNING:
            return replace(self, status=status, started_at=now)
        return replace(self, status=status, finished_at=now,
                       error_code=error.code if error else None,
                       error_message=str(error) if error else None)


def interrupted(job: AnalysisJob) -> AnalysisJob:
    return job.transition(Status.FAILED, JobError("interrupted", "Исполнитель остановлен"))
