import json
from pathlib import Path

import pytest

from school_lab.acceptance import InMemorySubmissionRepository, SubmissionService
from school_lab.validation import BackendAdapter


@pytest.fixture
def data_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def raw_submission(data_dir: Path) -> dict[str, object]:
    with (data_dir / "submissions.jsonl").open(encoding="utf-8") as source:
        return json.loads(next(source))


@pytest.fixture
def repository() -> InMemorySubmissionRepository:
    return InMemorySubmissionRepository()


@pytest.fixture
def adapter(repository: InMemorySubmissionRepository) -> BackendAdapter:
    return BackendAdapter(SubmissionService(repository))


def pytest_addoption(parser):
    parser.addoption("--postgres", action="store_true", help="Проверить БД во временных схемах PostgreSQL")
