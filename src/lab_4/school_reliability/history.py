from dataclasses import dataclass, field, replace
from datetime import UTC, datetime


@dataclass(frozen=True, slots=True)
class JobAttempt:
    job_id: str
    attempt_no: int
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    status: str = "running"
    finished_at: datetime | None = None
    duration_ms: int | None = None
    error_code: str | None = None

    def finish(self, status: str, error: str | None, end: datetime | None = None) -> "JobAttempt":
        if self.status != "running" or status not in {"failed", "cancelled", "succeeded", "timed_out"}:
            raise ValueError("Недопустимое завершение попытки")
        finished = end or datetime.now(UTC)
        ms = max(0, round((finished - self.started_at).total_seconds() * 1000))
        return replace(self, status=status, finished_at=finished, duration_ms=ms, error_code=error)
