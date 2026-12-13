from datetime import datetime
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from .acceptance import SubmissionService
from .errors import ErrorCode, SubmissionError
from .models import AIDeclaration, Acceptance, Submission


class StrictInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


def _validate_utf8(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PydanticCustomError("invalid_unicode", "Строка не представима в UTF-8") from exc
    return value


JsonString = Annotated[str, AfterValidator(_validate_utf8)]


class DeclarationInput(StrictInput):
    used: bool
    tool: JsonString | None
    purpose: JsonString | None
    verified_by_student: bool

    @field_validator("tool", "purpose")
    @classmethod
    def optional_string(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise PydanticCustomError("empty_string", "Допускается непустая строка либо null")
        return value

    @model_validator(mode="after")
    def require_use_details(self) -> Self:
        if self.used and (self.tool is None or self.purpose is None):
            raise PydanticCustomError("missing_use_details", "Укажите инструмент и цель использования ИИ")
        return self


class SubmissionInput(StrictInput):
    schema_version: int
    submission_id: JsonString
    student_id: JsonString
    assignment_id: JsonString
    submitted_at: JsonString
    text: JsonString
    code: JsonString
    template_id: JsonString | None
    ai_declaration: DeclarationInput

    @field_validator("schema_version")
    @classmethod
    def supported_version(cls, value: int) -> int:
        if value != 1:
            raise PydanticCustomError("unsupported_version", "Поддерживается версия схемы 1")
        return value

    @field_validator("submission_id", "student_id", "assignment_id", "template_id")
    @classmethod
    def nonempty_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise PydanticCustomError("empty_identifier", "Идентификатор должен быть непустым")
        return value

    @field_validator("submitted_at")
    @classmethod
    def timestamp_with_timezone(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise PydanticCustomError("bad_timestamp", "Ожидается дата и время в формате ISO 8601") from exc
        if parsed.utcoffset() is None:
            raise PydanticCustomError("missing_timezone", "Часовой пояс обязателен")
        return value

    @model_validator(mode="after")
    def require_content(self) -> Self:
        if not self.text.strip() and not self.code.strip():
            raise PydanticCustomError("missing_content", "Текст или код должны быть непустыми")
        return self

    def to_domain(self) -> Submission:
        return Submission(
            schema_version=self.schema_version,
            submission_id=self.submission_id,
            student_id=self.student_id,
            assignment_id=self.assignment_id,
            submitted_at=self.submitted_at,
            text=self.text,
            code=self.code,
            template_id=self.template_id,
            ai_declaration=AIDeclaration(
                used=self.ai_declaration.used,
                tool=self.ai_declaration.tool,
                purpose=self.ai_declaration.purpose,
                verified_by_student=self.ai_declaration.verified_by_student,
            ),
        )


def parse_submission(raw: object) -> Submission:
    try:
        return SubmissionInput.model_validate(raw).to_domain()
    except ValidationError as exc:
        issue = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        issue_type = issue["type"]
        field = ".".join(map(str, issue["loc"])) or "submission"
        if issue_type == "missing_content":
            field = "text/code"
        code: ErrorCode = "unsupported_version" if issue_type == "unsupported_version" else "schema_error"
        message = {
            "missing": "Обязательное поле отсутствует",
            "extra_forbidden": "Неизвестное поле не допускается",
            "string_type": "Ожидается строка",
            "int_type": "Ожидается целое число",
            "bool_type": "Ожидается булево значение true или false",
            "model_type": "Ожидается JSON-объект",
        }.get(issue_type, issue["msg"])
        raise SubmissionError(code, field, message) from exc


class BackendAdapter:
    def __init__(self, service: SubmissionService) -> None:
        self._service = service

    def accept_payload(self, raw: object) -> Acceptance:
        return self._service.accept(parse_submission(raw))
