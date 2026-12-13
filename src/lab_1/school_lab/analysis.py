from collections.abc import Callable
from typing import Protocol

from .acceptance import SubmissionRepository
from .models import Submission
from .reports import AnalysisContext, AnalysisFailure, AnalysisReport, validate_report


class Analyzer(Protocol):
    @property
    def analyzer_id(self) -> str: ...

    @property
    def analyzer_version(self) -> str: ...

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...


class AnalyzerRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], Analyzer]] = {}

    def register(self, name: str, factory: Callable[[], Analyzer]) -> None:
        if not name.strip() or name in self._factories:
            raise AnalysisFailure("Имя анализатора должно быть непустым и уникальным")
        self._factories[name] = factory

    def create(self, name: str) -> Analyzer:
        try:
            factory = self._factories[name]
        except KeyError as exc:
            raise AnalysisFailure(f"Неизвестный анализатор: {name}") from exc
        analyzer = factory()
        if analyzer.analyzer_id != name:
            raise AnalysisFailure("Имя регистрации расходится с analyzer_id")
        return analyzer


class AnalysisService:
    def __init__(self, repository: SubmissionRepository, registry: AnalyzerRegistry) -> None:
        self._repository = repository
        self._registry = registry

    def run(self, submission_id: str, analyzer_name: str, context: AnalysisContext) -> AnalysisReport:
        submission = self._repository.get(submission_id)
        if submission is None:
            raise AnalysisFailure("Анализ возможен только для принятой сдачи")
        if submission.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Контекст относится к другому заданию")
        try:
            analyzer = self._registry.create(analyzer_name)
            report = analyzer.analyze(submission, context)
        except AnalysisFailure:
            raise
        except Exception as exc:
            raise AnalysisFailure(f"Сбой анализатора {analyzer_name}") from exc
        validate_report(report, submission, context)
        if (report.analyzer_id, report.analyzer_version) != (analyzer.analyzer_id, analyzer.analyzer_version):
            raise AnalysisFailure("Отчёт не соответствует вызванному анализатору")
        return report
