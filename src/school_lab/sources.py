import json
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from .errors import SubmissionError


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SubmissionError("invalid_json", key, "Повтор ключа в JSON не допускается")
        result[key] = value
    return result


def _reject_constant(value: str) -> NoReturn:
    raise SubmissionError("invalid_json", "json", f"Недопустимое значение JSON: {value}")


def decode_json(line: str) -> object:
    try:
        return json.loads(line, object_pairs_hook=_unique_keys, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise SubmissionError("invalid_json", "json", f"Ошибка JSON около столбца {exc.colno}") from exc
    except ValueError as exc:
        raise SubmissionError("invalid_json", "json", "Не удалось разобрать значение JSON") from exc


@dataclass(frozen=True, slots=True)
class SourceRecord:
    line_no: int
    raw: object = None
    error: SubmissionError | None = None


class JSONLSource:
    def __init__(self, path: Path) -> None:
        self._path = path

    def open(self) -> AbstractContextManager[Iterator[SourceRecord]]:
        return self._open_records()

    @contextmanager
    def _open_records(self) -> Iterator[Iterator[SourceRecord]]:
        with self._path.open("rb") as handle:
            yield self._records(handle)

    @staticmethod
    def _records(lines: Iterator[bytes]) -> Iterator[SourceRecord]:
        for number, line in enumerate(lines, start=1):
            try:
                raw = decode_json(line.decode("utf-8"))
            except UnicodeDecodeError:
                error = SubmissionError("invalid_json", "json", "Ожидается строка в UTF-8")
                yield SourceRecord(number, error=error)
            except SubmissionError as exc:
                yield SourceRecord(number, error=exc)
            else:
                yield SourceRecord(number, raw=raw)
