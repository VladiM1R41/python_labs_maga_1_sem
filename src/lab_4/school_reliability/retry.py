"""Политика для операций, повтор которых безопасен."""
import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import isfinite
from typing import TypeVar

T = TypeVar("T")


class TransientError(Exception):
    """Адаптер явно сообщил о временной недоступности."""


def transient(exc: Exception) -> bool:
    cause = getattr(exc, "orig", exc)
    sqlstate = getattr(cause, "sqlstate", None) or ""
    return (isinstance(cause, (ConnectionError, TimeoutError, TransientError))
            or bool(getattr(exc, "connection_invalidated", False))
            or sqlstate.startswith("08") or sqlstate in {"40001", "40P01", "57P01", "57P03", "53300"})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = .5
    max_delay: float = 5
    jitter: float = .2
    random_value: Callable[[], float] = random.random
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    def __post_init__(self) -> None:
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("Нужно хотя бы одно выполнение")
        if (any(not isfinite(x) or x < 0 for x in (self.base_delay, self.max_delay, self.jitter))
                or self.base_delay > self.max_delay or self.jitter > 1):
            raise ValueError("Недопустимые параметры ожидания")

    def delay(self, failed_attempt: int) -> float:
        base = self.base_delay * 2 ** (failed_attempt - 1)
        return min(self.max_delay, base * (1 + self.jitter * self.random_value()))

    async def call(self, operation: Callable[[], Awaitable[T]],
                   on_retry: Callable[[int], None] | None = None) -> T:
        number = 1
        while True:
            try:
                return await operation()
            except Exception as exc:
                if not transient(exc) or number >= self.max_attempts:
                    raise
                if on_retry:
                    on_retry(number)
                await self.sleep(self.delay(number))
                number += 1
