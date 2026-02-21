"""Tests for circuit breaker state machine."""

import asyncio
import time
import pytest
from src.circuit_breaker import CircuitBreaker, CircuitOpenError, State


@pytest.fixture
def cb():
    return CircuitBreaker(
        name="test",
        failure_threshold=3,
        recovery_timeout=1,  # 1 second for fast tests
        half_open_max_calls=2,
    )


class TestCircuitBreaker:
    @pytest.mark.asyncio
    async def test_starts_closed(self, cb):
        assert cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_success_stays_closed(self, cb):
        async def ok():
            return "ok"

        result = await cb.call(ok)
        assert result == "ok"
        assert cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_opens_after_threshold(self, cb):
        async def fail():
            raise ValueError("boom")

        for _ in range(3):
            with pytest.raises(ValueError):
                await cb.call(fail)

        assert cb.state == State.OPEN

    @pytest.mark.asyncio
    async def test_rejects_when_open(self, cb):
        # Force open
        async def fail():
            raise ValueError("boom")

        for _ in range(3):
            with pytest.raises(ValueError):
                await cb.call(fail)

        with pytest.raises(CircuitOpenError):
            async def ok():
                return "ok"
            await cb.call(ok)

    @pytest.mark.asyncio
    async def test_half_open_after_timeout(self, cb):
        async def fail():
            raise ValueError("boom")

        for _ in range(3):
            with pytest.raises(ValueError):
                await cb.call(fail)

        assert cb.state == State.OPEN

        # Wait for recovery timeout
        await asyncio.sleep(1.1)
        assert cb.state == State.HALF_OPEN

    @pytest.mark.asyncio
    async def test_half_open_success_closes(self, cb):
        async def fail():
            raise ValueError("boom")

        for _ in range(3):
            with pytest.raises(ValueError):
                await cb.call(fail)

        await asyncio.sleep(1.1)
        assert cb.state == State.HALF_OPEN

        async def ok():
            return "ok"

        result = await cb.call(ok)
        assert result == "ok"
        assert cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_half_open_failure_reopens(self, cb):
        async def fail():
            raise ValueError("boom")

        for _ in range(3):
            with pytest.raises(ValueError):
                await cb.call(fail)

        await asyncio.sleep(1.1)
        assert cb.state == State.HALF_OPEN

        with pytest.raises(ValueError):
            await cb.call(fail)

        assert cb.state == State.OPEN

    @pytest.mark.asyncio
    async def test_manual_reset(self, cb):
        async def fail():
            raise ValueError("boom")

        for _ in range(3):
            with pytest.raises(ValueError):
                await cb.call(fail)

        assert cb.state == State.OPEN
        cb.reset()
        assert cb.state == State.CLOSED

    @pytest.mark.asyncio
    async def test_partial_failures_dont_open(self, cb):
        """Fewer failures than threshold keeps circuit closed."""
        async def fail():
            raise ValueError("boom")

        async def ok():
            return "ok"

        with pytest.raises(ValueError):
            await cb.call(fail)
        with pytest.raises(ValueError):
            await cb.call(fail)

        # 2 failures, threshold is 3 — should stay closed
        assert cb.state == State.CLOSED

        # A success should reset the counter
        await cb.call(ok)
        assert cb._failure_count == 0
