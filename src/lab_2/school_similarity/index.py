from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from school_lab.hashing import stable_hash

from .models import Document, Gram


@dataclass(frozen=True)
class IndexInfo:
    version: str
    implementation: str
    config_hash: str
    corpus_hash: str
    documents: int
    unique_features: int
    postings: int


class InvertedIndex:

    def __init__(self, documents: Mapping[str, Document]) -> None:
        self._postings: dict[tuple[str, Gram], list[str]] = defaultdict(list)
        for doc in documents.values():
            for gram in doc.positions:
                self._postings[doc.assignment_id, gram].append(doc.submission_id)
        config_hash = stable_hash(sorted({(d.assignment_id, d.config_hash) for d in documents.values()}))
        corpus_hash = stable_hash(sorted(d.content_hash for d in documents.values()))
        implementation = "inverted-1"
        self.info = IndexInfo(
            stable_hash([implementation, config_hash, corpus_hash]), implementation,
            config_hash, corpus_hash, len(documents), len(self._postings),
            sum(map(len, self._postings.values())),
        )

    def candidates(self, query: Document) -> set[str]:
        ids = set()
        for gram in query.positions:
            ids.update(self._postings.get((query.assignment_id, gram), ()))
        ids.discard(query.submission_id)
        return ids
