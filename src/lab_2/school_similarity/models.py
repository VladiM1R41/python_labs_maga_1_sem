from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from school_lab.reports import Evidence

type Gram = tuple[tuple[str, str], ...]
type Span = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Document:
    submission_id: str
    student_id: str
    assignment_id: str
    content_hash: str
    config_hash: str
    analyzer_version: str
    # Ключи образуют множество признаков, значение хранит первое вхождение.
    positions: Mapping[Gram, Span]
    template_ranges: tuple[Span, ...]
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Match:
    feature: Gram
    left: Evidence
    right: Evidence


@dataclass(frozen=True, slots=True)
class PairResult:
    left_id: str
    right_id: str
    assignment_id: str
    score: float | None
    status: Literal["ok", "invalid_source", "insufficient_data"]
    evidence: tuple[Match, ...]
    template_ranges: dict[str, tuple[Span, ...]]
    explanation: str
    analyzer_version: str
    config_hash: str
    review_required: bool | None
