"""Tests for metrics aggregation and time-window filtering."""

import aiosqlite
import pytest

from src import db
from src.metrics import get_cost_summary, prune_requests_older_than


async def _setup_memory_db(monkeypatch):
    conn = await aiosqlite.connect(":memory:")
    conn.row_factory = aiosqlite.Row
    await conn.executescript(db.SCHEMA)
    await conn.commit()
    monkeypatch.setattr(db, "_db", conn)
    return conn


@pytest.mark.asyncio
async def test_get_cost_summary_excludes_rows_older_than_window(monkeypatch):
    conn = await _setup_memory_db(monkeypatch)

    try:
        # Outside 24h window (older by 1 second) - should be excluded.
        await conn.execute(
            """INSERT INTO requests
               (timestamp, model_requested, model_used, provider, input_tokens,
                output_tokens, estimated_cost_usd, latency_ms, escalated)
               VALUES (
                 strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-24 hours', '-1 second'),
                 'proxy/haiku', 'anthropic/claude-3-haiku', 'openrouter',
                 111, 222, 1.111, 11, 0
               )"""
        )
        # Inside 24h window (newer by 1 second) - should be included.
        await conn.execute(
            """INSERT INTO requests
               (timestamp, model_requested, model_used, provider, input_tokens,
                output_tokens, estimated_cost_usd, latency_ms, escalated)
               VALUES (
                 strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-24 hours', '+1 second'),
                 'proxy/haiku', 'anthropic/claude-3-haiku', 'openrouter',
                 7, 3, 0.5, 42, 1
               )"""
        )
        await conn.commit()

        summary = await get_cost_summary(24)
        assert summary["total_requests"] == 1
        assert summary["total_cost_usd"] == 0.5
        assert summary["total_escalations"] == 1
        assert len(summary["by_model"]) == 1

        row = summary["by_model"][0]
        assert row["requests"] == 1
        assert row["input_tokens"] == 7
        assert row["output_tokens"] == 3
        assert row["cost_usd"] == 0.5
        assert row["avg_latency_ms"] == 42.0
        assert row["escalations"] == 1
    finally:
        await conn.close()
        monkeypatch.setattr(db, "_db", None)


@pytest.mark.asyncio
async def test_get_cost_summary_returns_empty_by_model_when_no_rows(monkeypatch):
    conn = await _setup_memory_db(monkeypatch)

    try:
        summary = await get_cost_summary(24)
        assert summary["period_hours"] == 24
        assert summary["total_requests"] == 0
        assert summary["total_cost_usd"] == 0.0
        assert summary["total_escalations"] == 0
        assert summary["by_model"] == []
    finally:
        await conn.close()
        monkeypatch.setattr(db, "_db", None)


# --- Retention pruning tests ---


@pytest.mark.asyncio
async def test_prune_deletes_rows_older_than_threshold(monkeypatch):
    """Row at T-30d-1s should be pruned."""
    conn = await _setup_memory_db(monkeypatch)

    try:
        await conn.execute(
            """INSERT INTO requests
               (timestamp, model_requested, model_used, provider, input_tokens,
                output_tokens, estimated_cost_usd, latency_ms, escalated)
               VALUES (
                 strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-30 days', '-1 second'),
                 'proxy/haiku', 'anthropic/claude-3-haiku', 'openrouter',
                 100, 200, 0.5, 50, 0
               )"""
        )
        await conn.commit()

        deleted = await prune_requests_older_than(30)
        assert deleted == 1

        cursor = await conn.execute("SELECT COUNT(*) as cnt FROM requests")
        row = await cursor.fetchone()
        assert row["cnt"] == 0
    finally:
        await conn.close()
        monkeypatch.setattr(db, "_db", None)


@pytest.mark.asyncio
async def test_prune_keeps_rows_within_threshold(monkeypatch):
    """Row at T-30d+1s should remain."""
    conn = await _setup_memory_db(monkeypatch)

    try:
        await conn.execute(
            """INSERT INTO requests
               (timestamp, model_requested, model_used, provider, input_tokens,
                output_tokens, estimated_cost_usd, latency_ms, escalated)
               VALUES (
                 strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-30 days', '+1 second'),
                 'proxy/haiku', 'anthropic/claude-3-haiku', 'openrouter',
                 100, 200, 0.5, 50, 0
               )"""
        )
        await conn.commit()

        deleted = await prune_requests_older_than(30)
        assert deleted == 0

        cursor = await conn.execute("SELECT COUNT(*) as cnt FROM requests")
        row = await cursor.fetchone()
        assert row["cnt"] == 1
    finally:
        await conn.close()
        monkeypatch.setattr(db, "_db", None)


@pytest.mark.asyncio
async def test_prune_empty_table_returns_zero(monkeypatch):
    """Pruning an empty table returns 0."""
    conn = await _setup_memory_db(monkeypatch)

    try:
        deleted = await prune_requests_older_than(30)
        assert deleted == 0
    finally:
        await conn.close()
        monkeypatch.setattr(db, "_db", None)
