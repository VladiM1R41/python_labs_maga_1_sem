from dataclasses import asdict, replace

import pytest

from school_backend.analysis import Catalog, analyze
from school_backend.jobs import AnalysisJob, JobError, Limits, Status
from school_backend.repository import MemoryRepository
from school_lab.reports import validate_report


@pytest.fixture
def job():
    return AnalysisJob("sub", "hash", "length", "1.0", "config", "user", "request", 1)


@pytest.mark.parametrize("final", [Status.SUCCEEDED, Status.CANCELLED, Status.TIMED_OUT, Status.FAILED])
def test_job_lifecycle(job, final):
    running = job.transition(Status.RUNNING)
    error = JobError("error", "ошибка") if final in (Status.FAILED, Status.TIMED_OUT) else None
    finished = running.transition(final, error)
    assert job.status == Status.QUEUED and job.started_at is None
    assert running.finished_at is None
    assert job.created_at <= finished.started_at <= finished.finished_at
    assert finished.finished_at.utcoffset().total_seconds() == 0
    assert finished.error_code == ("error" if error else None)
    for status in Status:
        with pytest.raises(JobError):
            finished.transition(status)


def test_job_cannot_skip_running(job):
    assert job.transition(Status.CANCELLED).started_at is None
    for status in (Status.FAILED, Status.SUCCEEDED, Status.TIMED_OUT, Status.QUEUED):
        with pytest.raises(JobError):
            job.transition(status)
    with pytest.raises(ValueError):
        job.transition(Status.RUNNING).transition(Status.FAILED)


@pytest.mark.parametrize("kwargs", [
    {"concurrency_limit": 0}, {"queue_limit": -1}, {"queue_limit": True},
    {"timeout_seconds": 0}, {"timeout_seconds": float("inf")}, {"timeout_seconds": float("nan")},
])
def test_limits(kwargs):
    with pytest.raises(ValueError):
        Limits(**kwargs)


@pytest.mark.asyncio
async def test_success_requires_report(job):
    repo = MemoryRepository()
    await repo.insert(job)
    running = job.transition(Status.RUNNING)
    await repo.save(running)
    with pytest.raises(ValueError):
        await repo.save(running.transition(Status.SUCCEEDED))
    assert await repo.job(job.job_id) == running


def test_similarity_evidence_and_no_foreign_ids(data_dir):
    catalog = Catalog.load(data_dir)
    item, other = catalog.groups["squares"][:2]
    request = catalog.prepare(item, "similarity")
    result = analyze(request)
    validate_report(result, item, request.context)
    assert result.findings[0].score == 1 and result.review_required
    assert 1 <= len(result.findings) <= 5
    assert result.findings[0].evidence
    assert all(e.submission_id == item.submission_id for f in result.findings for e in f.evidence)
    assert other.student_id not in str(asdict(result)) and other.submission_id not in str(asdict(result))
    # Копия того же автора и сама сдача не должны попасть в выдачу.
    same_author = replace(other, student_id=item.student_id)
    excluded = analyze(replace(request, corpus=(item, same_author)))
    assert excluded.findings[0].score is None and not excluded.review_required


def test_config_fingerprint(data_dir):
    catalog = Catalog.load(data_dir)
    item = catalog.groups["squares"][0]
    reduced = Catalog(catalog.assignments, catalog.configs, (item,))
    changed = Catalog.load(data_dir, threshold=.65)
    hashes = {c.prepare(item, "similarity").context.config_hash for c in (catalog, reduced, changed)}
    assert len(hashes) == 3
    assert changed.prepare(item, "length").context == catalog.prepare(item, "length").context


@pytest.mark.parametrize(("code", "score"), [("def incomplete(", None), ("", None), ("xyz = 4567", 0)])
def test_similarity_special_cases(data_dir, code, score):
    catalog = Catalog.load(data_dir)
    item = replace(catalog.groups["vowels"][0], code=code)
    result = analyze(catalog.prepare(item, "similarity"))
    assert not result.review_required
    assert result.findings[0].score == score
    assert result.findings[0].explanation
