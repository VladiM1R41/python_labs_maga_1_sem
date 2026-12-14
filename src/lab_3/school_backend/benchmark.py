import asyncio
import json
import platform
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import perf_counter

from school_lab.reports import AnalysisReport, validate_report
from school_lab.validation import parse_submission
from school_similarity.benchmark import load_rows

from .analysis import AnalysisInput, Catalog, analyze
from .runners import ProcessRunner

COUNT = 20
LIMIT = 3
DELAY = 0.2
SIZE = 1000
SEED = 42
REPEATS = 3


def requests() -> list[AnalysisInput]:
    base = Catalog.load(Path("data"))
    corpus = tuple(parse_submission(row) for row in load_rows(SIZE, SEED))
    catalog = Catalog(base.assignments, base.configs, corpus)
    return [catalog.prepare(item, "similarity") for item in corpus[:COUNT]]


async def batch(mode: str, inputs: list[AnalysisInput]) -> tuple[dict, list]:
    limit = 1 if mode in {"io_serial", "cpu_serial", "process_serial"} else LIMIT
    slots = asyncio.Semaphore(limit)
    loop = asyncio.get_running_loop()
    started = perf_counter()
    processes = ProcessRunner() if mode.startswith("process") else None
    pool = ThreadPoolExecutor(max_workers=limit) if mode == "threads" else None

    async def execute(item: AnalysisInput) -> AnalysisReport | None:
        async with slots:
            if mode.startswith("io"):
                await asyncio.sleep(DELAY)
                return None
            if processes is not None:
                return await processes.run(item)
            if pool is not None:
                return await loop.run_in_executor(pool, analyze, item)
            # Прямой вызов нужен только для последовательного контрольного замера.
            return analyze(item)

    try:
        results = await asyncio.gather(*(execute(i) for i in inputs), return_exceptions=True)
    finally:
        if pool is not None:
            pool.shutdown()
    elapsed = perf_counter() - started
    errors = 0
    observations = []
    for item, result in zip(inputs, results):
        if isinstance(result, BaseException):
            errors += 1
        elif isinstance(result, AnalysisReport):
            validate_report(result, item.submission, item.context)
            observations.append((result.findings, result.review_required))
    return {"wall_seconds": elapsed, "throughput": (len(inputs) - errors) / elapsed,
            "errors": errors}, observations


async def benchmark() -> dict:
    inputs = requests()
    runs = {mode: [] for mode in ("io_serial", "io_concurrent", "cpu_serial", "threads",
                                  "process_serial", "process_concurrent")}
    reference = None
    for _ in range(REPEATS):
        for mode, samples in runs.items():
            sample, results = await batch(mode, inputs)
            if not mode.startswith("io") and not sample["errors"]:
                if reference is None:
                    reference = results
                elif results != reference:
                    raise RuntimeError("Режимы вернули разные наблюдения")
            samples.append(sample)
    summary = {}
    for mode, samples in runs.items():
        summary[mode] = {
            "median_wall_seconds": median(s["wall_seconds"] for s in samples),
            "median_throughput": median(s["throughput"] for s in samples),
            "errors_total": sum(s["errors"] for s in samples),
            "runs": samples,
        }
    return {
        "python": platform.python_version(), "system": platform.system(),
        "jobs": len(inputs), "limit": LIMIT, "repeats": REPEATS, "delay_seconds": DELAY,
        "corpus_size": SIZE, "seed": SEED, "analyzer": "similarity",
        "results": summary,
    }


if __name__ == "__main__":
    result = asyncio.run(benchmark())
    print(json.dumps(result, indent=2))
    if any(entry["errors_total"] for entry in result["results"].values()):
        raise SystemExit("Зафиксированы ошибки. Файл с результатами не обновлён.")
    path = Path("lab_3_info/results/benchmark.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
