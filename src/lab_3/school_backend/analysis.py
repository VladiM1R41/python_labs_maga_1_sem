from dataclasses import dataclass
from pathlib import Path

from school_lab.analyzers import LengthAnalyzer, TemplateAnalyzer
from school_lab.application import build_application, load_assignments
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import Submission
from school_lab.reports import AnalysisContext, AnalysisReport, Assignment, Finding, make_report
from school_lab.sources import JSONLSource
from school_lab.validation import parse_submission
from school_similarity.config import Config, load_configs
from school_similarity.features import extract
from school_similarity.index import InvertedIndex
from school_similarity.service import SimilarityService

from .jobs import JobError


@dataclass(frozen=True, slots=True)
class AnalysisInput:
    submission: Submission
    context: AnalysisContext
    analyzer_id: str
    analyzer_version: str
    config: Config | None = None
    threshold: float = 0.30
    corpus: tuple[Submission, ...] = ()


TOP_K = 5


class SimilarityAnalyzer:
    analyzer_id = "similarity"
    analyzer_version = "1.0"

    def __init__(self, request: AnalysisInput) -> None:
        self.request = request

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        config = self.request.config
        if config is None:
            raise ValueError("Нет конфигурации анализа сходства")
        query = extract(submission, config)
        docs = {s.submission_id: extract(s, config) for s in self.request.corpus
                if s.submission_id != submission.submission_id and s.student_id != submission.student_id}
        findings = []
        review = False
        if query.error:
            findings.append(Finding("processing_error", None, (), "Синтаксическая ошибка Python."))
        elif not query.positions or not any(d.positions for d in docs.values()):
            findings.append(Finding("similarity", None, (), "Недостаточно данных для сравнения."))
        else:
            docs[query.submission_id] = query
            search = SimilarityService(docs, InvertedIndex(docs), self.request.threshold)
            for match in search.top_k(query.submission_id, k=TOP_K).matches:
                # Отчёт студента содержит координаты только его собственной работы.
                evidence = tuple(m.left for m in match.evidence)
                findings.append(Finding("similarity", match.score, evidence, match.explanation))
                review |= bool(match.review_required)
            if not findings:
                findings.append(Finding("similarity", 0.0, (), "Общих троек не найдено."))
        return make_report(submission, context, self.analyzer_id, self.analyzer_version,
                           tuple(findings), review_required=review)


VERSIONS = {cls.analyzer_id: cls.analyzer_version
            for cls in (LengthAnalyzer, TemplateAnalyzer, SimilarityAnalyzer)}


class Catalog:
    """Снимок учебных данных. Загружается один раз при сборке приложения."""

    def __init__(self, assignments: dict[str, Assignment], configs: dict[str, Config],
                 corpus: tuple[Submission, ...], threshold: float = 0.30) -> None:
        if not 0 <= threshold <= 1:
            raise ValueError("Порог вне диапазона")
        if len({s.submission_id for s in corpus}) != len(corpus):
            raise ValueError("Повтор ID в эталонном корпусе")
        self.assignments = assignments
        self.configs = configs
        self.threshold = threshold
        self.groups = {key: tuple(s for s in corpus if s.assignment_id == key) for key in configs}
        self.hashes = {key: stable_hash(sorted(submission_hash(s) for s in group))
                       for key, group in self.groups.items()}

    @classmethod
    def load(cls, data: Path, threshold: float = 0.30) -> "Catalog":
        lab2 = data / "lab_2"
        assignments = load_assignments(data / "assignments.json")
        assignments.update(load_assignments(lab2 / "assignments.json"))
        corpus = []
        with JSONLSource(lab2 / "submissions.jsonl").open() as records:
            for record in records:
                if record.error:
                    raise record.error
                corpus.append(parse_submission(record.raw))
        return cls(assignments, load_configs(lab2), tuple(corpus), threshold)

    def snapshot(self, request: AnalysisInput) -> dict[str, object]:
        """Параметры, с которыми поставлена задача. Вместо копии корпуса сохраняется его хеш."""
        assignment = request.context.assignment
        snapshot = {
            "assignment_id": assignment.assignment_id,
            "allowed_template": assignment.allowed_template,
            "requirements": list(assignment.requirements),
            "config_version": request.context.config_version,
        }
        if request.config is not None:
            snapshot.update({
                "templates": list(request.config.templates),
                "template_version": request.config.template_version,
                "method_version": request.config.analyzer_version,
                "n": request.config.n,
                "corpus_hash": self.hashes[assignment.assignment_id],
                "threshold": request.threshold,
                "k": TOP_K,
            })
        return snapshot

    def prepare(self, submission: Submission, analyzer_id: str) -> AnalysisInput:
        key = submission.assignment_id
        if key not in self.assignments or analyzer_id not in VERSIONS:
            raise JobError("invalid_request", "Неизвестное задание или анализатор")
        version = VERSIONS[analyzer_id]
        settings = {"analyzer_id": analyzer_id, "version": version}
        config = None
        corpus = ()
        if analyzer_id == "similarity":
            if key not in self.configs:
                raise JobError("invalid_request", "Для задания нет корпуса сравнения")
            config = self.configs[key]
            corpus = self.groups[key]
            settings.update({"config": config.digest, "corpus": self.hashes[key],
                             "threshold": str(self.threshold), "k": str(TOP_K)})
        context = AnalysisContext(self.assignments[key], config_version=stable_hash(settings))
        return AnalysisInput(submission, context, analyzer_id, version, config, self.threshold, corpus)


def analyze(request: AnalysisInput) -> AnalysisReport:
    app = build_application()
    app.repository.add(request.submission)
    app.registry.register("similarity", lambda: SimilarityAnalyzer(request))
    return app.analysis.run(request.submission.submission_id, request.analyzer_id, request.context)
