import asyncio
import os
import sys
from typing import Protocol

from pydantic import TypeAdapter

from school_lab.reports import AnalysisReport, Finding, make_report

from .analysis import AnalysisInput
from .jobs import JobError


class Runner(Protocol):
    async def run(self, request: AnalysisInput) -> AnalysisReport: ...


class ProcessRunner:
    def __init__(self) -> None:
        self._input = TypeAdapter(AnalysisInput)
        self._output = TypeAdapter(AnalysisReport)
        self.processes: set[asyncio.subprocess.Process] = set()

    async def _spawn(self) -> asyncio.subprocess.Process:
        # Не наследуем конфигурацию БД и токены приложения.
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG")
               if k in os.environ}
        return await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-m", "school_backend.worker", env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def run(self, request: AnalysisInput) -> AnalysisReport:
        # Внутренней задаче передаём отмену только один раз. Повторный cancel()
        # (например, от тайм-аута) не должен прервать получение дескриптора и очистку.
        operation = asyncio.create_task(self._run_process(request))
        try:
            return await asyncio.shield(operation)
        except asyncio.CancelledError:
            operation.cancel()
            cleanup = asyncio.gather(operation, return_exceptions=True)
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
            raise

    async def _run_process(self, request: AnalysisInput) -> AnalysisReport:
        payload = self._input.dump_json(request)
        startup = asyncio.create_task(self._spawn())
        # При отмене во время создания процесса сначала получаем его дескриптор.
        try:
            process = await asyncio.shield(startup)
        except asyncio.CancelledError:
            process = await startup
            if process.returncode is None:
                self._kill(process)
            await process.communicate()
            raise

        self.processes.add(process)
        exchange = asyncio.create_task(process.communicate(payload))
        try:
            output, _ = await asyncio.shield(exchange)
            if process.returncode != 0:
                raise JobError("analysis_failed", "Ошибка вычислительного процесса")
            return self._output.validate_json(output, strict=True)
        finally:
            if process.returncode is None:
                self._kill(process)
            await asyncio.gather(exchange, return_exceptions=True)
            await process.wait()
            self.processes.remove(process)

    @staticmethod
    def _kill(process: asyncio.subprocess.Process) -> None:
        try:
            process.kill()
        except ProcessLookupError:
            pass  # Процесс успел завершиться между проверкой и остановкой.


class ControlledRunner:
    """Только для тестов. До release адаптер ждёт, при fail возвращает ошибку."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.started: asyncio.Queue[str] = asyncio.Queue()
        self.fail: set[str] = set()
        self.active = self.peak = 0

    async def run(self, request: AnalysisInput) -> AnalysisReport:
        key = request.submission.submission_id
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.started.put_nowait(key)
        try:
            await self.release.wait()
            if key in self.fail:
                raise RuntimeError("Управляемая ошибка адаптера")
            finding = Finding("rubric_feedback", None, (), "Контрольное выполнение.")
            return make_report(request.submission, request.context, request.analyzer_id,
                               request.analyzer_version, (finding,))
        finally:
            self.active -= 1
