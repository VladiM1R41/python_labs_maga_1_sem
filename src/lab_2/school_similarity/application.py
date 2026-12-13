import json
from dataclasses import asdict
from itertools import combinations
from pathlib import Path

from .config import Config
from .corpus import load_documents, load_samples
from .service import SimilarityService
from .similarity import eligible


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def compare_corpus(data: Path, configs: dict[str, Config], output: Path,
                   threshold: float | None = None) -> int:
    docs = load_documents(data / "submissions.jsonl", configs)
    service = SimilarityService(docs, threshold=threshold)
    if any((data / name).exists() for name in ("splits.json", "pairs.jsonl", "provenance.json")):
        samples = load_samples(data, docs)
        ids = ((p.left_id, p.right_id) for sample in samples for p in sample.pairs)
    else:
        ids = ((a.submission_id, b.submission_id)
               for a, b in combinations(docs.values(), 2) if eligible(a, b))
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with output.open("w", encoding="utf-8", newline="\n") as stream:
        for a, b in ids:
            row = service.compare(a, b)
            record = {**asdict(row), "threshold": threshold}
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            count += 1
    return count
