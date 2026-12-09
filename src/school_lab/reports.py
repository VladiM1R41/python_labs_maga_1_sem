from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from .hashing import stable_hash, submission_hash
from .models import Submission


@dataclass(frozen=True, slots=True)
class Assignment:
    assignment_id: str
    allowed_template: str
    requirements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    assignment: Assignment
    config_version: str = "1"

    @property
    def config_hash(self) -> str:
        return stable_hash({"assignment": asdict(self.assignment), "mode": "baseline",
                            "config_version": self.config_version})


@dataclass(frozen=True, slots=True)
class Evidence:
    submission_id: str
    field: Literal["text", "code"]
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Finding:
    kind: Literal["similarity", "rubric_feedback", "processing_error"]
    score: float | None
    evidence: tuple[Evidence, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    report_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    findings: tuple[Finding, ...]
    created_at: str
    review_required: bool


class AnalysisFailure(Exception):
    """Анализатор не может сформировать корректный отчёт."""


def make_report(
    submission: Submission, context: AnalysisContext, analyzer_id: str, analyzer_version: str,
    findings: tuple[Finding, ...], *, review_required: bool = False,
) -> AnalysisReport:
    return AnalysisReport(
        report_id=str(uuid4()), submission_id=submission.submission_id,
        submission_hash=submission_hash(submission), analyzer_id=analyzer_id,
        analyzer_version=analyzer_version, config_hash=context.config_hash,
        findings=findings, created_at=datetime.now(timezone.utc).isoformat(),
        review_required=review_required,
    )


def validate_report(report: AnalysisReport, submission: Submission, context: AnalysisContext) -> None:
    if not isinstance(report, AnalysisReport):
        raise AnalysisFailure("Ожидается AnalysisReport")
    if report.submission_id != submission.submission_id or report.submission_hash != submission_hash(submission):
        raise AnalysisFailure("Отчёт ссылается на другую версию сдачи")
    if report.config_hash != context.config_hash:
        raise AnalysisFailure("Отчёт относится к другой конфигурации")
    identifiers = (report.report_id, report.analyzer_id, report.analyzer_version)
    if any(not isinstance(value, str) or not value.strip() for value in identifiers):
        raise AnalysisFailure("В отчёте отсутствует ID или версия анализатора")
    if type(report.review_required) is not bool:
        raise AnalysisFailure("review_required должен быть булевым значением")
    try:
        created_at = datetime.fromisoformat(report.created_at)
    except (TypeError, ValueError) as exc:
        raise AnalysisFailure("Некорректная дата отчёта") from exc
    if created_at.utcoffset() is None:
        raise AnalysisFailure("В дате отчёта отсутствует часовой пояс")
    if not isinstance(report.findings, tuple):
        raise AnalysisFailure("Отчёт должен содержать кортеж наблюдений")

    line_counts = {"text": len(submission.text.splitlines()), "code": len(submission.code.splitlines())}
    for finding in report.findings:
        if not isinstance(finding, Finding) or finding.kind not in ("similarity", "rubric_feedback", "processing_error"):
            raise AnalysisFailure("Некорректный вид наблюдения")
        score = finding.score
        if score is not None and (type(score) not in (int, float) or not 0 <= score <= 1):
            raise AnalysisFailure("score должен быть конечным числом от 0 до 1 или null")
        if not isinstance(finding.explanation, str) or not finding.explanation.strip():
            raise AnalysisFailure("Наблюдение должно содержать пояснение")
        if not isinstance(finding.evidence, tuple):
            raise AnalysisFailure("Наблюдение должно содержать кортеж ссылок")
        for evidence in finding.evidence:
            if not isinstance(evidence, Evidence) or evidence.submission_id != submission.submission_id:
                raise AnalysisFailure("Evidence ссылается на неизвестную сдачу")
            if evidence.field not in ("text", "code"):
                raise AnalysisFailure("Evidence должно ссылаться на текст или код")
            if type(evidence.start_line) is not int or type(evidence.end_line) is not int:
                raise AnalysisFailure("Номера строк evidence должны быть целыми числами")
            if not 1 <= evidence.start_line <= evidence.end_line <= line_counts[evidence.field]:
                raise AnalysisFailure("Диапазон evidence выходит за границы исходного содержимого")
