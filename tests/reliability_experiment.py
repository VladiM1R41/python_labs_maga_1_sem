"""Отдельный эксперимент с теми же точками отказа, что и в интеграционных тестах."""
import json
import platform
import random
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from school_backend.analysis import Catalog
from school_backend.postgres import PostgresRepository
from school_backend.repository import MemoryRepository
from school_backend.runners import ControlledRunner
from school_backend.service import JobService
from school_reliability.retry import RetryPolicy, TransientError
from test_recovery import crash_run, storage_run

SEED = 42
COUNT = 20
REPEATS = 3
BASE_DELAY = .02


async def batch(catalog, raw, failures):
    runner = ControlledRunner()
    runner.release.set()
    success = runner.run
    calls = Counter()

    async def unstable(request):
        key = request.submission.submission_id
        calls[key] += 1
        if failures is None:
            raise ValueError("permanent")
        if calls[key] <= failures:
            raise TransientError()
        return await success(request)

    runner.run = unstable
    policy = RetryPolicy(base_delay=BASE_DELAY, random_value=random.Random(SEED).random)
    async with JobService(MemoryRepository(), catalog, runner=runner, policy=policy) as svc:
        for i in range(COUNT):
            await svc.submit({**raw, "submission_id": str(i)})
        start = perf_counter()
        for i in range(COUNT):
            await svc.enqueue(str(i), "length", user="one", idempotency_key=str(i))
        await svc.wait_idle()
        elapsed = perf_counter() - start
        result = await svc.diagnostics((raw["assignment_id"],))
        result["reports"] = sum([len(await svc.get_reports(str(i))) for i in range(COUNT)])
        result["wall_ms"] = round(elapsed * 1000, 3)
        expected = 0 if failures in (None, 3) else COUNT
        assert result["reports"] == result["statuses"]["succeeded"] == expected
        assert result["errors"] == COUNT - expected
        assert sum(calls.values()) == result["attempts"] == COUNT * min(3, (failures or 0) + 1)
        return result


async def database_return(engine, catalog, raw, key):
    class Outage(PostgresRepository):
        offline = True

        async def recover(self):
            if self.offline:
                raise ConnectionError
            return await super().recover()

        async def ping(self):
            return False if self.offline else await super().ping()

    repo = Outage(async_sessionmaker(engine))
    policy = RetryPolicy(base_delay=0)
    async with JobService(repo, catalog, policy=policy) as svc:
        down = await svc.ready()
    repo.offline = False
    runner = ControlledRunner()
    runner.release.set()
    async with JobService(repo, catalog, runner=runner) as svc:
        up = await svc.ready()
        await svc.submit({**raw, "submission_id": key})
        job = await svc.enqueue(key, "length", user="one", idempotency_key=key)
        await svc.wait_idle()
        assert not down and up and (await svc.get_job(job.job_id)).status == "succeeded"
        return {"ready_offline": down, "ready_after_restart": up, "reports": len(await svc.get_reports(key))}


@pytest.mark.asyncio
async def test_experiment(engine, raw_submission, request, data_dir):
    output = Path(request.config.getoption("--reliability-output") or ".lab-check/repeat")
    catalog = Catalog.load(data_dir)
    runs = {}
    for mode, failures in {"healthy": 0, "one_failure": 1, "two_failures": 2,
                           "permanent": None, "exhausted": 3}.items():
        runs[mode] = [await batch(catalog, raw_submission, failures) for _ in range(REPEATS)]
    for point in ("before", "after"):
        for name, run in (("crash", crash_run), ("commit", storage_run)):
            label = f"{name}_{point}"
            runs[label] = [await run(engine, raw_submission, point, f"{label}-{i}") for i in range(REPEATS)]
    runs["outage"] = [await database_return(engine, catalog, raw_submission, f"outage-{i}")
                      for i in range(REPEATS)]
    medians = {mode: {key: median(r[key] for r in results)
                      for key in ("wall_ms", "mean_ms", "recovery_ms") if key in results[0]}
               for mode, results in runs.items() if "wall_ms" in results[0] or "recovery_ms" in results[0]}
    result = {"python": platform.python_version(), "system": platform.system(), "seed": SEED,
              "repeats": REPEATS, "batch_size": COUNT, "max_attempts": 3, "base_delay_s": BASE_DELAY,
              "jitter": .2, "concurrency": 3, "medians": medians, "runs": runs}
    output.mkdir(parents=True, exist_ok=True)
    (output / "reliability.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
