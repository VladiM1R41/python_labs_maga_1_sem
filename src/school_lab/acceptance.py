from typing import Protocol

from .errors import SubmissionError
from .hashing import submission_hash
from .models import Acceptance, Submission


class SubmissionRepository(Protocol):
    def get(self, submission_id: str) -> Submission | None: ...

    def add(self, submission: Submission) -> None: ...


class InMemorySubmissionRepository:
    def __init__(self) -> None:
        self._submissions: dict[str, Submission] = {}

    def get(self, submission_id: str) -> Submission | None:
        return self._submissions.get(submission_id)

    def add(self, submission: Submission) -> None:
        if submission.submission_id in self._submissions:
            raise SubmissionError("conflict", "submission_id", "Идентификатор уже сохранён")
        self._submissions[submission.submission_id] = submission

    def __len__(self) -> int:
        return len(self._submissions)


class SubmissionService:
    def __init__(self, repository: SubmissionRepository) -> None:
        self._repository = repository

    def accept(self, submission: Submission) -> Acceptance:
        digest = submission_hash(submission)
        previous = self._repository.get(submission.submission_id)
        if previous is not None:
            if digest != submission_hash(previous):
                raise SubmissionError(
                    "conflict", "submission_id", "Для новой версии требуется новый ID"
                )
            return Acceptance("duplicate", previous, digest)

        self._repository.add(submission)
        return Acceptance("accepted", submission, digest)
