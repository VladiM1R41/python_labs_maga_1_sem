from dataclasses import replace
from pathlib import Path

import pytest

from school_lab.analysis import Analyzer
from school_lab.analyzers import DeclarationAnalyzer, LengthAnalyzer, TemplateAnalyzer, template_ranges
from school_lab.application import build_application, load_assignments
from school_lab.models import Submission
from school_lab.reports import AnalysisContext, AnalysisFailure, AnalysisReport, Assignment, Evidence, validate_report
from school_lab.validation import parse_submission


@pytest.fixture
def context(data_dir: Path) -> AnalysisContext:
    return AnalysisContext(load_assignments(data_dir / "assignments.json")["assignment-01"])


@pytest.mark.parametrize("analyzer", [LengthAnalyzer(), TemplateAnalyzer()])
def test_analyzer_contract(analyzer: Analyzer, raw_submission: dict[str, object], context: AnalysisContext) -> None:
    value = parse_submission(raw_submission)
    first = analyzer.analyze(value, context)
    second = analyzer.analyze(value, context)
    for report in (first, second):
        validate_report(report, value, context)
        assert report.analyzer_id == analyzer.analyzer_id
        assert report.analyzer_version == analyzer.analyzer_version
        assert report.findings and report.findings[0].explanation
    assert first.findings == second.findings
    assert first.config_hash == second.config_hash
    assert first.submission_hash == second.submission_hash
    assert first.report_id != second.report_id


def test_length_keeps_original_line_numbers(raw_submission: dict[str, object], context: AnalysisContext) -> None:
    value = parse_submission({**raw_submission, "text": "\n A \n\t\nB", "code": "\nreturn 1\n"})
    finding = LengthAnalyzer().analyze(value, context).findings[0]
    assert finding.kind == "rubric_feedback" and finding.score is None
    assert finding.explanation == "Непустые строки: текст — 2, код — 1."
    assert [(item.field, item.start_line, item.end_line) for item in finding.evidence] == [
        ("text", 2, 2), ("text", 4, 4), ("code", 2, 2),
    ]


@pytest.mark.parametrize(
    ("code", "template", "expected"),
    [("\na\nb\n\na\nb\n", "a\nb\n", ((2, 3), (5, 6))),
     ("a\n b\n", "a\nb\n", ()), ("a\n", " \n", ()), ("c\n", "a\n", ())],
)
def test_exact_template_ranges(code: str, template: str, expected: tuple[tuple[int, int], ...]) -> None:
    assert template_ranges(code, template) == expected


def test_template_report_marks_allowed_match(raw_submission: dict[str, object], context: AnalysisContext) -> None:
    value = parse_submission(raw_submission)
    finding = TemplateAnalyzer().analyze(value, context).findings[0]
    assert finding.kind == "similarity" and finding.score is None
    assert "разрешены" in finding.explanation
    assert finding.evidence == (Evidence("sub-001", "code", 1, 1),)


@pytest.mark.parametrize("start,end", [(0, 1), (2, 1), (1, 999), (True, 1)])
def test_out_of_bounds_evidence_is_rejected(
    start: int, end: int, raw_submission: dict[str, object], context: AnalysisContext,
) -> None:
    value = parse_submission(raw_submission)
    report = LengthAnalyzer().analyze(value, context)
    invalid = replace(report.findings[0], evidence=(Evidence("sub-001", "code", start, end),))
    with pytest.raises(AnalysisFailure):
        validate_report(replace(report, findings=(invalid,)), value, context)


@pytest.mark.parametrize("score", [True, float("nan"), 1.5])
def test_invalid_scores_are_rejected(score: float, raw_submission: dict[str, object], context: AnalysisContext) -> None:
    value = parse_submission(raw_submission)
    report = LengthAnalyzer().analyze(value, context)
    invalid = replace(report.findings[0], score=score)
    with pytest.raises(AnalysisFailure, match="score"):
        validate_report(replace(report, findings=(invalid,)), value, context)


class FailingAnalyzer:
    analyzer_id = "failing"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        raise RuntimeError("test failure")


class BadReportAnalyzer:
    analyzer_id = "invalid-report"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        valid = LengthAnalyzer().analyze(submission, context)
        return replace(valid, analyzer_id=self.analyzer_id, submission_hash="wrong")


@pytest.mark.parametrize("analyzer_type", [FailingAnalyzer, BadReportAnalyzer])
def test_failed_analysis_preserves_submission(
    analyzer_type: type[Analyzer], raw_submission: dict[str, object], context: AnalysisContext,
) -> None:
    app = build_application()
    value = app.adapter.accept_payload(raw_submission).submission
    name = analyzer_type().analyzer_id
    app.registry.register(name, analyzer_type)
    with pytest.raises(AnalysisFailure):
        app.analysis.run(value.submission_id, name, context)
    assert app.repository.get(value.submission_id) is value
    assert app.analysis.run(value.submission_id, "length", context).findings


def test_context_must_match_submission(raw_submission: dict[str, object]) -> None:
    app = build_application()
    value = app.adapter.accept_payload(raw_submission).submission
    with pytest.raises(AnalysisFailure, match="другому заданию"):
        app.analysis.run(value.submission_id, "template", AnalysisContext(Assignment("other", "", ())))


def test_config_hash_changes_with_template(raw_submission: dict[str, object], context: AnalysisContext) -> None:
    changed = replace(context, assignment=replace(context.assignment, allowed_template="new"))
    assert changed.config_hash != context.config_hash
    assert replace(context, config_version="2").config_hash != context.config_hash
    value = parse_submission(raw_submission)
    with pytest.raises(AnalysisFailure, match="конфигурации"):
        validate_report(TemplateAnalyzer().analyze(value, context), value, changed)


def test_declaration_plugin_connects_by_registry(raw_submission: dict[str, object], context: AnalysisContext) -> None:
    app = build_application()
    raw_submission["ai_declaration"] = {
        "used": True, "tool": "учебный помощник", "purpose": "разбор ошибки", "verified_by_student": False,
    }
    value = app.adapter.accept_payload(raw_submission).submission
    app.registry.register("declaration", DeclarationAnalyzer)
    report = app.analysis.run(value.submission_id, "declaration", context)
    assert report.analyzer_id == "declaration"
    assert report.review_required
    assert "разбор ошибки" in report.findings[0].explanation
    malformed = replace(value, ai_declaration=replace(value.ai_declaration, purpose=None))
    with pytest.raises(AnalysisFailure, match="инструмент и цель"):
        DeclarationAnalyzer().analyze(malformed, context)
