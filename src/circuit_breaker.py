"""Circuit breaker — state machine: CLOSED -> OPEN -> HALF_OPEN -> CLOSED."""

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from enum import Enum
from typing import Any

from src.config import CB_FAILURE_THRESHOLD, CB_HALF_OPEN_MAX_CALLS, CB_RECOVERY_TIMEOUT

logger = logging.getLogger("proxy.circuit_breaker")


class State(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitOpenError(Exception):
    """Raised when the circuit is open and calls are rejected."""


class CircuitBreaker:
    def __init__(
        self,
        name: str = "openrouter",
        failure_threshold: int = CB_FAILURE_THRESHOLD,
        recovery_timeout: int = CB_RECOVERY_TIMEOUT,
        half_open_max_calls: int = CB_HALF_OPEN_MAX_CALLS,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls

        self._state = State.CLOSED
        self._failure_count = 0
        self._last_failure_time: float = 0
        self._half_open_calls = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> State:
        # Check if we should transition from OPEN -> HALF_OPEN
        if self._state == State.OPEN:
            if time.monotonic() - self._last_failure_time >= self.recovery_timeout:
                self._state = State.HALF_OPEN
                self._half_open_calls = 0
                logger.info(f"[{self.name}] OPEN -> HALF_OPEN (recovery timeout elapsed)")
        return self._state

    @property
    def is_open(self) -> bool:
        return self.state == State.OPEN

    async def call(self, fn: Callable[[], Coroutine[Any, Any, Any]]):
        """Execute an async callable through the circuit breaker.

        Args:
            fn: A zero-arg async callable (e.g. ``lambda: provider.call(req)``).
                The coroutine is only created when the circuit is not open,
                preventing resource leaks.
        """
        async with self._lock:
            current = self.state

            if current == State.OPEN:
                raise CircuitOpenError(
                    f"Circuit breaker [{self.name}] is OPEN — "
                    f"rejecting call (recovery in {self._time_until_recovery():.0f}s)"
                )

            if current == State.HALF_OPEN and self._half_open_calls >= self.half_open_max_calls:
                raise CircuitOpenError(
                    f"Circuit breaker [{self.name}] HALF_OPEN limit reached"
                )

            if current == State.HALF_OPEN:
                self._half_open_calls += 1

        # Create and execute the coroutine outside the lock
        try:
            result = await fn()
            await self._on_success()
            return result
        except Exception as e:
            await self._on_failure(e)
            raise

    async def _on_success(self) -> None:
        async with self._lock:
            if self._state == State.HALF_OPEN:
                logger.info(f"[{self.name}] HALF_OPEN -> CLOSED (success)")
                self._state = State.CLOSED
            self._failure_count = 0

    async def _on_failure(self, error: Exception) -> None:
        async with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.monotonic()

            if self._state == State.HALF_OPEN:
                logger.warning(f"[{self.name}] HALF_OPEN -> OPEN (failure: {error})")
                self._state = State.OPEN
            elif self._failure_count >= self.failure_threshold:
                logger.warning(
                    f"[{self.name}] CLOSED -> OPEN "
                    f"({self._failure_count} consecutive failures)"
                )
                self._state = State.OPEN

    def _time_until_recovery(self) -> float:
        elapsed = time.monotonic() - self._last_failure_time
        return max(0, self.recovery_timeout - elapsed)

    def reset(self) -> None:
        """Manual reset — for testing or admin."""
        self._state = State.CLOSED
        self._failure_count = 0
        self._half_open_calls = 0
