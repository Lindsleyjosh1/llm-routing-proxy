"""Request recording and cost summary queries."""

import json
import logging
import os

from src import db
from src.config import estimate_cost

logger = logging.getLogger("proxy.metrics")

METRICS_RETENTION_DAYS = int(os.environ.get("METRICS_RETENTION_DAYS", "30"))


async def record_request(
    *,
    model_requested: str,
    model_used: str,
    provider: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    quality_score: float | None = None,
    quality_issues: list[str] | None = None,
    escalated: bool = False,
    error: str | None = None,
    stop_reason: str | None = None,
    triage_score: int | None = None,
    triage_complexity: str | None = None,
    triage_signals: list[str] | None = None,
    triage_model_selected: str | None = None,
    triage_capped: bool | None = None,
    triage_capped_reason: str | None = None,
) -> None:
    """Insert a completed request record."""
    cost = estimate_cost(model_used, input_tokens, output_tokens)
    conn = await db.get_db()
    await conn.execute(
        """INSERT INTO requests
           (model_requested, model_used, provider, input_tokens, output_tokens,
            estimated_cost_usd, latency_ms, quality_score, quality_issues,
            escalated, error, stop_reason, triage_score, triage_complexity,
            triage_signals, triage_model_selected, triage_capped, triage_capped_reason)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            model_requested,
            model_used,
            provider,
            input_tokens,
            output_tokens,
            cost,
            latency_ms,
            quality_score,
            json.dumps(quality_issues) if quality_issues else None,
            1 if escalated else 0,
            error,
            stop_reason,
            triage_score,
            triage_complexity,
            json.dumps(triage_signals) if triage_signals else None,
            triage_model_selected,
            None if triage_capped is None else (1 if triage_capped else 0),
            triage_capped_reason,
        ),
    )
    await conn.commit()


async def record_circuit_breaker_event(
    provider: str, event_type: str, error_message: str | None = None
) -> None:
    conn = await db.get_db()
    await conn.execute(
        "INSERT INTO circuit_breaker_events (provider, event_type, error_message) VALUES (?, ?, ?)",
        (provider, event_type, error_message),
    )
    await conn.commit()


async def prune_requests_older_than(days: int) -> int:
    """Delete request rows older than `days`. Returns count deleted."""
    conn = await db.get_db()
    cursor = await conn.execute(
        "DELETE FROM requests WHERE datetime(timestamp) < datetime('now', ? || ' days')",
        (f"-{days}",),
    )
    await conn.commit()
    deleted = cursor.rowcount
    if deleted:
        logger.info("Pruned %d request rows older than %d days", deleted, days)
    return deleted


async def get_cost_summary(hours: int = 24) -> dict:
    """Aggregate cost/request stats by provider and model."""
    conn = await db.get_db()
    window = f"-{hours}"

    totals_cursor = await conn.execute(
        """SELECT
               COUNT(*) as total_requests,
               COALESCE(SUM(estimated_cost_usd), 0.0) as total_cost_usd,
               COALESCE(SUM(escalated), 0) as total_escalations
           FROM requests
           WHERE datetime(timestamp) > datetime('now', ? || ' hours')""",
        (window,),
    )
    totals = await totals_cursor.fetchone()

    cursor = await conn.execute(
        """SELECT
               provider,
               model_used,
               COUNT(*) as request_count,
               COALESCE(SUM(input_tokens), 0) as total_input_tokens,
               COALESCE(SUM(output_tokens), 0) as total_output_tokens,
               COALESCE(SUM(estimated_cost_usd), 0.0) as total_cost_usd,
               COALESCE(AVG(latency_ms), 0) as avg_latency_ms,
               COALESCE(SUM(escalated), 0) as escalation_count
           FROM requests
           WHERE datetime(timestamp) > datetime('now', ? || ' hours')
           GROUP BY provider, model_used
           ORDER BY total_cost_usd DESC""",
        (window,),
    )
    rows = await cursor.fetchall()
    return {
        "period_hours": hours,
        "total_requests": int(totals["total_requests"]) if totals else 0,
        "total_cost_usd": round(float(totals["total_cost_usd"]), 6) if totals else 0.0,
        "total_escalations": int(totals["total_escalations"]) if totals else 0,
        "by_model": [
            {
                "provider": row["provider"],
                "model": row["model_used"],
                "requests": row["request_count"],
                "input_tokens": row["total_input_tokens"],
                "output_tokens": row["total_output_tokens"],
                "cost_usd": round(row["total_cost_usd"], 6),
                "avg_latency_ms": round(row["avg_latency_ms"], 0) if row["avg_latency_ms"] else 0,
                "escalations": row["escalation_count"],
            }
            for row in rows
        ],
    }
