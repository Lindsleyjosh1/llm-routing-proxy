"""SQLite connection management via aiosqlite."""

import os
from pathlib import Path

import aiosqlite

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "proxy_metrics.db"
# Optional explicit override for tests/tooling.
DB_PATH: Path | None = None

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
    stop_reason TEXT,
    triage_score INTEGER,
    triage_complexity TEXT,
    triage_signals TEXT,
    triage_model_selected TEXT,
    triage_capped INTEGER,
    triage_capped_reason TEXT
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

REQUEST_TABLE_MIGRATIONS: dict[str, str] = {
    "triage_score": "INTEGER",
    "triage_complexity": "TEXT",
    "triage_signals": "TEXT",
    "triage_model_selected": "TEXT",
    "triage_capped": "INTEGER",
    "triage_capped_reason": "TEXT",
}


async def _ensure_request_columns(conn: aiosqlite.Connection) -> None:
    """Backfill new request columns on existing databases."""
    cursor = await conn.execute("PRAGMA table_info(requests)")
    rows = await cursor.fetchall()
    existing = {row["name"] for row in rows}

    for column_name, column_type in REQUEST_TABLE_MIGRATIONS.items():
        if column_name in existing:
            continue
        await conn.execute(
            f"ALTER TABLE requests ADD COLUMN {column_name} {column_type}"
        )


def _resolve_db_path() -> Path:
    """Resolve SQLite path with override precedence."""
    if DB_PATH is not None:
        return DB_PATH

    env_path = os.getenv("DB_PATH")
    if env_path:
        return Path(env_path)

    return DEFAULT_DB_PATH


async def init() -> aiosqlite.Connection:
    """Open the database and create tables if needed."""
    global _db

    db_path = _resolve_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    _db = await aiosqlite.connect(str(db_path))
    _db.row_factory = aiosqlite.Row
    await _db.executescript(SCHEMA)
    await _ensure_request_columns(_db)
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
