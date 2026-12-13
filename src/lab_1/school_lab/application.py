from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, field_validator
from pydantic_core import PydanticCustomError

from .acceptance import InMemorySubmissionRepository, SubmissionService
from .analysis import AnalysisService, AnalyzerRegistry
from .analyzers import LengthAnalyzer, TemplateAnalyzer
from .reports import Assignment
from .sources import decode_json
from .validation import BackendAdapter, JsonString, StrictInput


class AssignmentInput(StrictInput):
    assignment_id: JsonString
    allowed_template: JsonString
    requirements: list[JsonString]

    @field_validator("assignment_id")
    @classmethod
    def nonempty_id(cls, value: str) -> str:
        if not value.strip():
            raise PydanticCustomError("empty_identifier", "Идентификатор задания должен быть непустым")
        return value


def load_assignments(path: Path) -> dict[str, Assignment]:
    raw_data = decode_json(path.read_text(encoding="utf-8"))
    inputs = TypeAdapter(list[AssignmentInput]).validate_python(raw_data, strict=True)
    assignments: dict[str, Assignment] = {}
    for value in inputs:
        if value.assignment_id in assignments:
            raise ValueError(f"Повтор идентификатора задания: {value.assignment_id}")
        assignments[value.assignment_id] = Assignment(
            value.assignment_id, value.allowed_template, tuple(value.requirements),
        )
    return assignments


@dataclass(frozen=True, slots=True)
class Application:
    repository: InMemorySubmissionRepository
    adapter: BackendAdapter
    registry: AnalyzerRegistry
    analysis: AnalysisService


def build_application() -> Application:
    repository = InMemorySubmissionRepository()
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    registry.register("template", TemplateAnalyzer)
    return Application(
        repository, BackendAdapter(SubmissionService(repository)), registry,
        AnalysisService(repository, registry),
    )
