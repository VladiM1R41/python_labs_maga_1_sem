from .models import Submission
from .reports import AnalysisContext, AnalysisFailure, AnalysisReport, Evidence, Finding, make_report


def nonempty_line_numbers(content: str) -> tuple[int, ...]:
    return tuple(number for number, line in enumerate(content.splitlines(), start=1) if line.strip())


class LengthAnalyzer:
    analyzer_id = "length"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        text_lines = nonempty_line_numbers(submission.text)
        code_lines = nonempty_line_numbers(submission.code)
        evidence = (
            tuple(Evidence(submission.submission_id, "text", number, number) for number in text_lines)
            + tuple(Evidence(submission.submission_id, "code", number, number) for number in code_lines)
        )
        explanation = f"Непустые строки: текст — {len(text_lines)}, код — {len(code_lines)}."
        finding = Finding("rubric_feedback", None, evidence, explanation)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,))


def template_ranges(code: str, template: str) -> tuple[tuple[int, int], ...]:
    if not template.strip():
        return ()
    code_lines = code.splitlines()
    template_lines = template.splitlines()
    width = len(template_lines)
    return tuple(
        (index + 1, index + width)
        for index in range(len(code_lines) - width + 1)
        if code_lines[index:index + width] == template_lines
    )


class TemplateAnalyzer:
    analyzer_id = "template"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        if submission.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Контекст относится к другому заданию")
        matches = template_ranges(submission.code, context.assignment.allowed_template)
        evidence = tuple(Evidence(submission.submission_id, "code", start, end) for start, end in matches)
        explanation = "Точных совпадений с шаблоном нет."
        if matches:
            explanation = f"Блоков шаблона найдено: {len(matches)}. Эти совпадения разрешены."
        finding = Finding("similarity", None, evidence, explanation)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,))


class DeclarationAnalyzer:
    analyzer_id = "declaration"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        declaration = submission.ai_declaration
        explanation = "Использование ИИ не заявлено."
        if declaration.used:
            tool, purpose = declaration.tool, declaration.purpose
            if not tool or not tool.strip() or not purpose or not purpose.strip():
                raise AnalysisFailure("Для заявленного использования ИИ нужны инструмент и цель")
            explanation = f"Использование ИИ заявлено. Инструмент: {tool}. Цель: {purpose}."
        finding = Finding("rubric_feedback", None, (), explanation)
        return make_report(
            submission, context, self.analyzer_id, self.analyzer_version, (finding,),
            review_required=declaration.used and not declaration.verified_by_student,
        )
