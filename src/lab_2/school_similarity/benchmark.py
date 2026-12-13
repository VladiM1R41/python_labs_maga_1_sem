import cProfile
import io
import platform
import pstats
import random
import re
import tracemalloc
from collections.abc import Callable, Iterator
from dataclasses import asdict
from importlib.metadata import version
from json import dumps
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

from .config import Config
from .corpus import load_documents
from .index import InvertedIndex
from .models import Document
from .service import SearchResult, SimilarityService
from .similarity import score_pair

SEED = 42


def _environment() -> dict[str, str]:
    """Краткое описание среды без номеров сборок ОС и ревизии процессора."""
    system = platform.system()
    if system == "Windows":
        system = f"Windows {platform.release()}"
    machine = platform.machine()
    arch = "x64" if machine.lower() in {"amd64", "x86_64"} else machine
    cpu = re.match(r"(?:Intel64|AMD64|x86) Family \d+ Model \d+\b", platform.processor())
    return {
        "python": platform.python_version(),
        "os": f"{system} {arch}".strip(),
        "cpu": cpu.group() if cpu else arch or "unknown",
        "pydantic": version("pydantic"),
    }


def load_rows(size: int, seed: int) -> Iterator[dict[str, object]]:
    """Учебная нагрузка. В каждой задаче несколько семейств коротких выражений."""
    rng = random.Random(seed)
    for i in range(size):
        group = i % 2
        suffix = rng.randrange(32)
        name = f"v{suffix}"
        if group == 0:
            bodies = ("def solve({x}):\n    return sum(t*t for t in {x} if t >= 0)",
                      "solve = lambda {x}: sum(map(lambda a: max(a, 0)**2, {x}))",
                      "def squares_{s}({x}):\n    return sum([u**2 for u in {x} if u > 0])")
        else:
            bodies = ('def solve({x}):\n    return sum(c in "aeiou" for c in {x}.lower())',
                      'solve = lambda {x}: len(re.findall("[aeiou]", {x}, re.I))',
                      'def count_{s}({x}):\n    return sum({x}.lower().count(y) for y in "aeiou")')
        template = "from typing import Iterable" if group == 0 else "import re"
        yield {
            "schema_version": 1, "submission_id": f"load-{i}", "student_id": f"user-{i}",
            "assignment_id": ("squares", "vowels")[group], "submitted_at": "2026-09-10T12:00:00Z",
            "template_id": None, "text": "Нагрузочный пример",
            "code": template + "\n" + rng.choice(bodies).format(x=name, s=suffix) + "\n",
            "ai_declaration": {"used": True, "tool": "ИИ", "purpose": "Учебная нагрузка",
                               "verified_by_student": False},
        }


def measure(operation: Callable[[], object], repeats: int) -> dict[str, Any]:
    times, peaks = [], []
    for _ in range(repeats):
        start = perf_counter()
        result = operation()
        times.append(perf_counter() - start)
        del result
    for _ in range(repeats):
        tracemalloc.start()
        try:
            result = operation()
            peaks.append(tracemalloc.get_traced_memory()[1])
            del result
        finally:
            tracemalloc.stop()
    return {"seconds": times, "median_seconds": median(times),
            "peak_bytes": peaks, "median_peak_bytes": median(peaks)}


def _batch(service: SimilarityService, queries: list[str]) -> list[SearchResult]:
    return [service.top_k(key, 5) for key in queries]


def _check_retrieval(docs: dict[str, Document], queries: list[str],
                     full: SimilarityService, fast: SimilarityService) -> dict[str, Any]:
    expected = lost = 0
    for key in queries:
        query = docs[key]
        positive = {doc.submission_id for doc in full.candidates(query)
                    if (score_pair(query, doc) or 0) > 0}
        candidates = {doc.submission_id for doc in fast.candidates(query)}
        expected += len(positive)
        lost += len(positive - candidates)
    return {"positive_reference": expected, "missing": lost,
            "candidate_recall": (expected - lost) / expected if expected else None,
            "loss_percent": 100 * lost / expected if expected else None}


def _run(path: Path, configs: dict[str, Config], repeats: int,
         profile_path: Path | None) -> dict[str, Any]:
    docs = load_documents(path, configs)
    queries = random.Random(SEED).sample(sorted(docs), 20)
    preparation = measure(lambda: load_documents(path, configs), repeats)
    construction = measure(lambda: InvertedIndex(docs), repeats)
    index = InvertedIndex(docs)
    full = SimilarityService(docs)
    fast = SimilarityService(docs, index)
    results = _batch(full, queries)
    indexed = _batch(fast, queries)
    same = all(a.matches == b.matches for a, b in zip(results, indexed, strict=True))
    baseline = measure(lambda: _batch(full, queries), repeats)
    filtered = measure(lambda: _batch(fast, queries), repeats)
    if profile_path is not None:
        profiler = cProfile.Profile()
        prepared = profiler.runcall(load_documents, path, configs)
        postings = profiler.runcall(InvertedIndex, prepared)
        profiler.runcall(_batch, SimilarityService(prepared), queries)
        profiler.runcall(_batch, SimilarityService(prepared, postings), queries)
        out = io.StringIO()
        pstats.Stats(profiler, stream=out).strip_dirs().sort_stats("cumulative").print_stats(30)
        profile_path.write_text(out.getvalue().rstrip() + "\n", encoding="utf-8", newline="\n")
    return {
        "size": len(docs), "queries": queries, "index": asdict(index.info),
        "preparation": preparation, "build_index": construction,
        "full_scan": {**baseline, "comparisons": sum(r.comparisons for r in results)},
        "inverted_index": {**filtered, "comparisons": sum(r.comparisons for r in indexed)},
        "speedup": baseline["median_seconds"] / filtered["median_seconds"],
        "same_top_5": same, **_check_retrieval(docs, queries, full, fast),
    }


def benchmark(configs: dict[str, Config], output: Path, sizes: tuple[int, ...] = (100, 1000, 5000),
              repeats: int = 3) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with TemporaryDirectory() as temp:
        path = Path(temp) / "load.jsonl"
        for size in sizes:
            with path.open("w", encoding="utf-8", newline="\n") as file:
                for row in load_rows(size, SEED):
                    file.write(dumps(row, ensure_ascii=False) + "\n")
            profile = output / "profile.txt" if size == max(sizes) else None
            results.append(_run(path, configs, repeats, profile))
    return {
        "environment": _environment(),
        "seed": SEED, "k": 5, "query_count": 20, "repeats": repeats,
        "config": {key: asdict(value) for key, value in configs.items()}, "runs": results,
    }
