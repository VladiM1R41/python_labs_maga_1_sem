from collections.abc import Hashable, Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from school_lab.hashing import stable_hash
from school_lab.sources import decode_json

from .config import Config
from .corpus import Sample, load_documents, load_samples
from .index import InvertedIndex
from .service import SimilarityService
from .similarity import score_pair

type Score = float | None
type Observations = list[tuple[bool, Score]]


def ratio(a: int, b: int) -> Score:
    return a / b if b else None


def metrics(rows: Observations, threshold: float) -> dict[str, int | Score]:
    tp = fp = fn = tn = skipped = positives_skipped = 0
    for actual, score in rows:
        if score is None:
            skipped += 1
            positives_skipped += int(actual)
        elif score >= threshold:
            if actual:
                tp += 1
            else:
                fp += 1
        elif actual:
            fn += 1
        else:
            tn += 1
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "undefined": skipped, "undefined_rate": ratio(skipped, len(rows)),
        "positive_undefined": positives_skipped,
        "recall_all_positives": ratio(tp, tp + fn + positives_skipped),
    }


def choose_threshold(rows: Observations) -> float:
    if not any(actual and score is not None for actual, score in rows):
        raise ValueError("Для настройки нужны определённые положительные пары")
    thresholds = {v for _, v in rows if v is not None}
    thresholds.update((0.0, 1.000001))  # Последняя граница отключает все сигналы.
    return max(thresholds, key=lambda t: (metrics(rows, t)["f1"], t))


def _scores(sample: Sample, index: InvertedIndex | None = None) -> tuple[Observations, int]:
    docs = sample.documents
    candidates = {}
    if index is not None:
        candidates = {key: index.candidates(doc) for key, doc in docs.items()}
    rows = []
    comparisons = 0
    for pair in sample.pairs:
        a, b = docs[pair.left_id], docs[pair.right_id]
        if index is None or b.submission_id in candidates[a.submission_id]:
            score = score_pair(a, b)
            comparisons += 1
        elif a.error or b.error or not (a.positions or b.positions):
            score = None
        else:
            # При полном индексе отсутствие общей тройки означает пустое пересечение.
            score = 0.0
        rows.append((pair.derivation_relation, score))
    return rows, comparisons


def retrieval_counts[T: Hashable](reference: Iterable[T], candidates: Iterable[T]) -> dict[str, int | Score]:
    expected, found = set(reference), set(candidates)
    missing = len(expected - found)
    return {
        "positive_reference": len(expected), "candidates": len(found), "missing": missing,
        "candidate_recall": ratio(len(expected) - missing, len(expected)),
        "loss_percent": ratio(100 * missing, len(expected)),
    }


def _assess(sample: Sample, threshold: float) -> dict[str, Any]:
    index = InvertedIndex(sample.documents)
    full = SimilarityService(sample.documents, threshold=threshold)
    fast = SimilarityService(sample.documents, index, threshold)
    base, total = _scores(sample)
    filtered, comparisons = _scores(sample, index)
    reference, candidates = set(), set()
    errors = []
    for pair, (_, score), (_, second) in zip(sample.pairs, base, filtered, strict=True):
        a, b = pair.left_id, pair.right_id
        if score is not None and score > 0:
            reference.add((a, b))
        if b in index.candidates(sample.documents[a]):
            candidates.add((a, b))
        for method, result in (("full_scan", score), ("inverted_index", second)):
            if result is not None and (result >= threshold) != pair.derivation_relation:
                errors.append({"method": method, "left_id": a, "right_id": b, "score": result,
                               "kind": "FN" if pair.derivation_relation else "FP"})
    return {
        "index": asdict(index.info),
        "full_scan": {"comparisons": total, **metrics(base, threshold)},
        "inverted_index": {"comparisons": comparisons, **metrics(filtered, threshold)},
        "retrieval": retrieval_counts(reference, candidates),
        "same_scores": base == filtered,
        "same_top_5": all(full.top_k(key).matches == fast.top_k(key).matches
                          for key, doc in sample.documents.items() if not doc.error),
        "errors": errors,
    }


def evaluate(data: Path, configs: dict[str, Config]) -> dict[str, Any]:
    docs = load_documents(data / "submissions.jsonl", configs)
    tune, test = load_samples(data, docs)
    tune_rows, _ = _scores(tune)
    threshold = choose_threshold(tune_rows)
    manifest = {
        "config": {key: asdict(value) for key, value in configs.items()},
        "corpus_hash": stable_hash(sorted(doc.content_hash for doc in docs.values())),
        "split": decode_json((data / "splits.json").read_text(encoding="utf-8")),
        "labels_hash": stable_hash([pair.model_dump() for s in (tune, test) for pair in s.pairs]),
        "origin_hash": stable_hash(decode_json((data / "provenance.json").read_text(encoding="utf-8"))),
        "threshold": threshold, "evaluation_version": "1",
    }
    return {
        "report_version": stable_hash(manifest), **manifest,
        "tune": _assess(tune, threshold), "test": _assess(test, threshold),
    }
