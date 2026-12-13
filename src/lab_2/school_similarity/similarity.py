from collections.abc import Set
from heapq import nsmallest

from school_lab.reports import Evidence

from .models import Document, Match, PairResult


def jaccard(a: Set, b: Set) -> float | None:
    common = len(a & b)
    union = len(a) + len(b) - common
    return common / union if union else None


def eligible(left: Document, right: Document) -> bool:
    return (left.assignment_id == right.assignment_id
            and left.student_id != right.student_id
            and left.submission_id != right.submission_id)


def score_pair(left: Document, right: Document) -> float | None:
    if left.error or right.error:
        return None
    return jaccard(left.positions.keys(), right.positions.keys())


def explain(left: Document, right: Document, score: float | None,
            threshold: float | None = None) -> PairResult:
    evidence = ()
    if left.error or right.error:
        status = "invalid_source"
        message = " ".join(f"{d.submission_id}: {d.error}" for d in (left, right) if d.error)
    elif score is None:
        status = "insufficient_data"
        message = "Недостаточно данных. В обеих работах нет значимых троек токенов."
    else:
        status = "ok"
        common = left.positions.keys() & right.positions.keys()
        evidence = tuple(
            Match(key, Evidence(left.submission_id, "code", *left.positions[key]),
                  Evidence(right.submission_id, "code", *right.positions[key]))
            for key in nsmallest(3, common)
        )
        message = f"Общих троек токенов: {len(common)}. Сходство само по себе не доказывает нарушение."
    if left.template_ranges or right.template_ranges:
        message += " Совпадения с разрешённым шаблоном исключены."
    return PairResult(
        left.submission_id, right.submission_id, left.assignment_id, score, status, evidence,
        {"left": left.template_ranges, "right": right.template_ranges}, message,
        left.analyzer_version, left.config_hash,
        None if threshold is None or score is None else score >= threshold,
    )
