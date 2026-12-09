import argparse
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .analyzers import DeclarationAnalyzer
from .application import build_application, load_assignments
from .importing import ImportSummary, import_source
from .models import Submission
from .reports import AnalysisContext
from .sources import JSONLSource


def _mixed_import(corpus: Path, invalid: Path) -> ImportSummary:
    with corpus.open(encoding="utf-8") as source, invalid.open(encoding="utf-8") as broken:
        first, second = next(source), next(source)
        invalid_line = next(broken)
    conflict = json.loads(first)
    conflict["text"] += " Изменённое содержимое с прежним ID."
    with TemporaryDirectory(prefix="school-lab-") as temporary:
        mixed = Path(temporary) / "mixed.jsonl"
        lines = (first, invalid_line, first, json.dumps(conflict, ensure_ascii=False), second)
        mixed.write_text("\n".join(line.rstrip("\r\n") for line in lines) + "\n", encoding="utf-8")
        return import_source(JSONLSource(mixed), build_application().adapter)


def run_demo(data_dir: Path) -> dict[str, object]:
    app = build_application()
    assignments = load_assignments(data_dir / "assignments.json")
    corpus = data_dir / "submissions.jsonl"
    invalid = data_dir / "invalid_submissions.jsonl"
    source = JSONLSource(corpus)

    started = perf_counter()
    first = import_source(source, app.adapter)
    import_ms = (perf_counter() - started) * 1000
    repeated = import_source(source, app.adapter)
    invalid_summary = import_source(JSONLSource(invalid), build_application().adapter)

    started = perf_counter()
    reports = []
    declaration_submission: Submission | None = None
    for submission_id in first.accepted:
        submission = app.repository.get(submission_id)
        if submission is None:
            raise RuntimeError(f"Принятая сдача отсутствует: {submission_id}")
        if declaration_submission is None and submission.ai_declaration.used:
            declaration_submission = submission
        context = AnalysisContext(assignments[submission.assignment_id])
        for analyzer_name in ("length", "template"):
            reports.append(app.analysis.run(submission_id, analyzer_name, context))
    analysis_ms = (perf_counter() - started) * 1000

    app.registry.register("declaration", DeclarationAnalyzer)
    declaration_example = None
    if declaration_submission is not None:
        context = AnalysisContext(assignments[declaration_submission.assignment_id])
        declaration_example = asdict(app.analysis.run(declaration_submission.submission_id, "declaration", context))
    return {
        "accepted": len(first.accepted),
        "duplicate": len(repeated.duplicate),
        "reports": len(reports),
        "invalid_corpus": asdict(invalid_summary),
        "mixed_import": asdict(_mixed_import(corpus, invalid)),
        "report_examples": [asdict(report) for report in reports[:2]],
        "declaration_example": declaration_example,
        "timing_ms": {"import": round(import_ms, 3), "analysis": round(analysis_ms, 3)},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Демонстрация основного Backend-трека ЛР 1")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="каталог учебных данных")
    arguments = parser.parse_args()
    print(json.dumps(run_demo(arguments.data_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
