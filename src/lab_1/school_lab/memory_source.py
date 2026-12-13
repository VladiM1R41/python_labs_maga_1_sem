from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from copy import deepcopy

from .sources import SourceRecord


class InMemorySource:
    def __init__(self, records: Iterable[object]) -> None:
        self._records = tuple(deepcopy(record) for record in records)

    @contextmanager
    def open(self) -> Iterator[Iterator[SourceRecord]]:
        yield (SourceRecord(number, deepcopy(raw)) for number, raw in enumerate(self._records, start=1))
