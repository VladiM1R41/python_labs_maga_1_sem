from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Protocol

from .errors import ErrorDetails, SubmissionError
from .sources import SourceRecord
from .validation import BackendAdapter


class SubmissionSource(Protocol):
    def open(self) -> AbstractContextManager[Iterator[SourceRecord]]: ...


class ImportErrorDetails(ErrorDetails):
    line_no: int


@dataclass(slots=True)
class ImportSummary:
    accepted: list[str] = field(default_factory=list)
    duplicate: list[str] = field(default_factory=list)
    errors: list[ImportErrorDetails] = field(default_factory=list)


def import_source(source: SubmissionSource, adapter: BackendAdapter) -> ImportSummary:
    summary = ImportSummary()
    with source.open() as records:
        for record in records:
            try:
                if record.error is not None:
                    raise record.error
                result = adapter.accept_payload(record.raw)
            except SubmissionError as exc:
                summary.errors.append({"line_no": record.line_no, **exc.to_dict()})
                continue
            accepted_ids = summary.accepted if result.status == "accepted" else summary.duplicate
            accepted_ids.append(result.submission.submission_id)
    return summary
