import json
from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict
from pathlib import Path

import pytest

from school_lab.acceptance import InMemorySubmissionRepository
from school_lab.errors import SubmissionError
from school_lab.importing import import_source
from school_lab.sources import JSONLSource, decode_json
from school_lab.validation import BackendAdapter, SubmissionInput, parse_submission


def test_dto_builds_an_immutable_domain_object(raw_submission: dict[str, object]) -> None:
    before = deepcopy(raw_submission)
    value = SubmissionInput.model_validate(raw_submission).to_domain()
    assert asdict(value) == before == raw_submission
    with pytest.raises(FrozenInstanceError):
        setattr(value, "code", "replacement")
    with pytest.raises(FrozenInstanceError):
        setattr(value.ai_declaration, "used", True)


def test_duplicate_conflict_and_new_version(
    raw_submission: dict[str, object], adapter: BackendAdapter,
    repository: InMemorySubmissionRepository,
) -> None:
    accepted = adapter.accept_payload(raw_submission)
    reordered = dict(reversed(list(raw_submission.items())))
    duplicate = adapter.accept_payload(reordered)
    assert accepted.status == "accepted"
    assert duplicate.status == "duplicate"
    assert duplicate.content_hash == accepted.content_hash
    assert duplicate.submission is accepted.submission
    with pytest.raises(SubmissionError) as raised:
        adapter.accept_payload({**raw_submission, "code": f"{raw_submission['code']}\n"})
    assert (raised.value.code, raised.value.field) == ("conflict", "submission_id")
    assert len(repository) == 1
    assert repository.get("sub-001") is accepted.submission
    new = adapter.accept_payload({**raw_submission, "submission_id": "new-version", "code": "# new"})
    assert new.status == "accepted"
    assert new.content_hash != accepted.content_hash
    assert len(repository) == 2


@pytest.mark.parametrize("value", ['{broken', '', '{"used":true,"used":false}', '{"n":NaN}'])
def test_invalid_json(value: str) -> None:
    with pytest.raises(SubmissionError) as raised:
        decode_json(value)
    assert raised.value.code == "invalid_json"


@pytest.mark.parametrize(
    ("patch", "error_field"),
    [
        ({"submitted_at": "2026-09-01T10:01:00"}, "submitted_at"),
        ({"student_id": "  "}, "student_id"),
        ({"unknown": True}, "unknown"),
        ({"schema_version": True}, "schema_version"),
        ({"template_id": " "}, "template_id"),
        ({"code": 10}, "code"),
        ({"code": "\ud800"}, "code"),
        ({"text": " ", "code": "\n"}, "text/code"),
        ({"ai_declaration": {"used": False}}, "ai_declaration.tool"),
        ({"ai_declaration": {"used": False, "tool": None, "purpose": None,
                             "verified_by_student": True, "unknown": True}}, "ai_declaration.unknown"),
        ({"ai_declaration": {"used": "false", "tool": None, "purpose": None,
                             "verified_by_student": True}}, "ai_declaration.used"),
        ({"ai_declaration": {"used": True, "tool": None, "purpose": None,
                             "verified_by_student": True}}, "ai_declaration"),
    ],
)
def test_schema_error_preserves_input(
    raw_submission: dict[str, object], patch: dict[str, object], error_field: str,
) -> None:
    raw_submission.update(patch)
    before = deepcopy(raw_submission)
    with pytest.raises(SubmissionError) as raised:
        parse_submission(raw_submission)
    assert raised.value.code == "schema_error"
    assert raised.value.field == error_field
    assert raised.value.message
    assert raw_submission == before


def test_unsupported_version(raw_submission: dict[str, object]) -> None:
    with pytest.raises(SubmissionError) as raised:
        parse_submission({**raw_submission, "schema_version": 2})
    assert (raised.value.code, raised.value.field) == ("unsupported_version", "schema_version")


def test_import_continues_after_bad_line(
    tmp_path: Path, raw_submission: dict[str, object], adapter: BackendAdapter,
    repository: InMemorySubmissionRepository,
) -> None:
    path = tmp_path / "mixed.jsonl"
    first = json.dumps(raw_submission)
    conflict = json.dumps({**raw_submission, "text": "changed"})
    second = json.dumps({**raw_submission, "submission_id": "sub-next"})
    path.write_text("\n".join([first, "{broken", first, conflict, second]) + "\n", encoding="utf-8")
    result = import_source(JSONLSource(path), adapter)
    assert result.accepted == ["sub-001", "sub-next"]
    assert result.duplicate == ["sub-001"]
    assert [(error["line_no"], error["code"]) for error in result.errors] == [
        (2, "invalid_json"), (4, "conflict"),
    ]
    assert repository.get("sub-001") == parse_submission(raw_submission)


def test_invalid_corpus(data_dir: Path, adapter: BackendAdapter) -> None:
    result = import_source(JSONLSource(data_dir / "invalid_submissions.jsonl"), adapter)
    assert not result.accepted and not result.duplicate
    assert [error["line_no"] for error in result.errors] == list(range(1, 10))


def test_missing_file_is_not_a_record_error(tmp_path: Path, adapter: BackendAdapter) -> None:
    with pytest.raises(FileNotFoundError):
        import_source(JSONLSource(tmp_path / "missing.jsonl"), adapter)
