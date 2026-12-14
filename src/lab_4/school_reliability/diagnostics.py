"""В JSON попадают только служебные поля, определённые приложением."""
import json
import logging
from datetime import UTC, datetime
from typing import Protocol

logger = logging.getLogger("school.jobs")


class JobInfo(Protocol):
    @property
    def job_id(self) -> str: ...
    @property
    def correlation_id(self) -> str | None: ...
    @property
    def analyzer_version(self) -> str: ...


def event(name: str, job: JobInfo | None = None, *, status: str, number: int | None = None,
          job_id: str | None = None, ms: int | None = None, error: str | None = None) -> None:
    level = logging.WARNING if error else logging.INFO
    logger.log(level, json.dumps({
        "timestamp": datetime.now(UTC).isoformat(), "event": name,
        "level": logging.getLevelName(level), "correlation_id": job.correlation_id if job else None,
        "job_id": job.job_id if job else job_id, "attempt_no": number, "status": status,
        "duration_ms": ms, "error_code": error,
        "analyzer_version": job.analyzer_version if job else None,
    }, ensure_ascii=False))


def configure_logging() -> None:
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())
    logger.setLevel(logging.INFO)
    logger.propagate = False


def summary(rows: list[tuple[str, float | None, int]], statuses: list[str]) -> dict:
    counts = dict.fromkeys(statuses, 0)
    durations = []
    attempts = retries = 0
    for status, ms, number in rows:
        counts[status] += 1
        attempts += number
        retries += max(0, number - 1)
        if ms is not None:
            durations.append(ms)
    return {
        "jobs": len(rows), "statuses": counts, "attempts": attempts, "retries": retries,
        "errors": counts["failed"] + counts["timed_out"],
        "total_ms": round(sum(durations), 3),
        "mean_ms": round(sum(durations) / len(durations), 3) if durations else None,
    }
