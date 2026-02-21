"""SQLite connection management via aiosqlite."""

import os
from pathlib import Path

import aiosqlite

DB_PATH = Path(
    os.environ.get("DB_PATH", str(Path(__file__).resolve().parent.parent / "proxy_metrics.db"))
)

_db: aiosqlite.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    model_requested TEXT NOT NULL,
    model_used TEXT NOT NULL,
    provider TEXT NOT NULL,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    estimated_cost_usd REAL DEFAULT 0.0,
    latency_ms INTEGER DEFAULT 0,
    quality_score REAL,
    quality_issues TEXT,
    escalated INTEGER DEFAULT 0,
    error TEXT,
    stop_reason TEXT
);

CREATE TABLE IF NOT EXISTS circuit_breaker_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    provider TEXT NOT NULL,
    event_type TEXT NOT NULL,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_requests_timestamp
ON requests(timestamp);

CREATE INDEX IF NOT EXISTS idx_requests_provider_model
ON requests(provider, model_used);
"""


async def init() -> aiosqlite.Connection:
    """Open the database and create tables if needed."""
    global _db
    _db = await aiosqlite.connect(str(DB_PATH))
    _db.row_factory = aiosqlite.Row
    await _db.executescript(SCHEMA)
    await _db.commit()

    # WAL mode and tuning PRAGMAs for production durability
    await _db.execute("PRAGMA journal_mode=WAL")
    await _db.execute("PRAGMA synchronous=NORMAL")
    await _db.execute("PRAGMA busy_timeout=5000")

    return _db


async def get_db() -> aiosqlite.Connection:
    if _db is None:
        raise RuntimeError("Database not initialized — call db.init() first")
    return _db


async def close() -> None:
    global _db
    if _db is not None:
        await _db.close()
        _db = None
