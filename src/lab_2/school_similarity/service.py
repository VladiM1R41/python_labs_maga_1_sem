from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from heapq import nsmallest
from typing import Protocol

from .models import Document, PairResult
from .similarity import eligible, explain, score_pair


class CandidateSource(Protocol):
    def candidates(self, query: Document) -> Iterable[str]: ...


@dataclass(frozen=True, slots=True)
class SearchResult:
    matches: tuple[PairResult, ...]
    comparisons: int
    undefined: int


class SimilarityService:
    def __init__(self, documents: Mapping[str, Document],
                 source: CandidateSource | None = None, threshold: float | None = None) -> None:
        if threshold is not None and not 0 <= threshold <= 1.000001:
            raise ValueError("Недопустимый порог проверки")
        self.documents = documents
        self.source = source
        self.threshold = threshold

    def _get(self, key: str) -> Document:
        try:
            return self.documents[key]
        except KeyError as exc:
            raise ValueError(f"Неизвестная сдача {key}") from exc

    def candidates(self, query: Document) -> Iterable[Document]:
        ids = self.documents if self.source is None else self.source.candidates(query)
        for key in ids:
            candidate = self._get(key)
            if eligible(query, candidate):
                yield candidate

    def compare(self, left_id: str, right_id: str) -> PairResult:
        left, right = self._get(left_id), self._get(right_id)
        if not eligible(left, right):
            raise ValueError("Нужны разные студенты одного задания")
        return explain(left, right, score_pair(left, right), self.threshold)

    def top_k(self, submission_id: str, k: int = 5) -> SearchResult:
        if type(k) is not int or k < 1:
            raise ValueError("k должно быть положительным целым числом")
        query = self._get(submission_id)
        if query.error:
            raise ValueError(query.error)
        comparisons = undefined = 0

        def ranked() -> Iterable[tuple[float, str]]:
            nonlocal comparisons, undefined
            for doc in self.candidates(query):
                score = score_pair(query, doc)
                comparisons += 1
                if score is None:
                    undefined += 1
                elif score > 0:
                    yield -score, doc.submission_id

        matches = tuple(explain(query, self._get(key), -negative, self.threshold)
                        for negative, key in nsmallest(k, ranked()))
        return SearchResult(matches, comparisons, undefined)
