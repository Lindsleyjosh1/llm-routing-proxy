"""Rule-based classifier for proxy/auto request routing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from src.config import AUTO_TRIAGE
from src.schemas import ChatRequest

Complexity = Literal["low", "medium", "high"]


@dataclass(slots=True)
class TriageDecision:
    score: int
    complexity: Complexity
    signals: list[str]
    ideal_model: str
    model_selected: str
    capped: bool
    capped_reason: str | None


def _rank_to_complexity(rank: int) -> Complexity:
    if rank <= 0:
        return "low"
    if rank == 1:
        return "medium"
    return "high"


def _complexity_to_rank(score: int) -> int:
    if score <= AUTO_TRIAGE.thresholds.low_max:
        return 0
    if score <= AUTO_TRIAGE.thresholds.medium_max:
        return 1
    return 2


def _rank_to_model(rank: int) -> str:
    if rank <= 0:
        return AUTO_TRIAGE.tier_map.low
    if rank == 1:
        return AUTO_TRIAGE.tier_map.medium
    return AUTO_TRIAGE.tier_map.high


def _model_to_rank(model: str | None) -> int | None:
    if not model:
        return None
    if model == AUTO_TRIAGE.tier_map.low:
        return 0
    if model == AUTO_TRIAGE.tier_map.medium:
        return 1
    if model == AUTO_TRIAGE.tier_map.high:
        return 2
    return None


def _system_text(system: Any) -> str:
    if system is None:
        return ""
    if isinstance(system, str):
        return system
    if not isinstance(system, list):
        return str(system)

    parts: list[str] = []
    for block in system:
        if isinstance(block, dict):
            text = block.get("text")
        else:
            text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)


def _contains_structured_text(text: str) -> bool:
    return ("{" in text and "}" in text) or ("<" in text and ">" in text)


def _schema_depth(value: Any, depth: int = 0) -> int:
    if isinstance(value, dict):
        if not value:
            return depth + 1
        return max(_schema_depth(child, depth + 1) for child in value.values())
    if isinstance(value, list):
        if not value:
            return depth + 1
        return max(_schema_depth(child, depth + 1) for child in value)
    return depth


def _is_complex_tool_schema(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False

    if any(key in schema for key in ("oneOf", "anyOf", "allOf", "if", "then", "else")):
        return True

    if _schema_depth(schema) >= 5:
        return True

    properties = schema.get("properties")
    if isinstance(properties, dict):
        for prop in properties.values():
            if isinstance(prop, dict) and prop.get("type") in {"array", "object"}:
                return True

    return False


def _has_image_content(request_data: ChatRequest) -> bool:
    for message in request_data.messages:
        content = message.content
        if not isinstance(content, list):
            continue
        for block in content:
            block_type = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
            if block_type == "image":
                return True
    return False


def _estimate_input_tokens(request_data: ChatRequest) -> int:
    payload = request_data.model_dump(
        include={"messages", "system", "tools"},
        exclude_none=True,
    )
    serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    if not serialized:
        return 0
    return max(1, len(serialized) // 4)


def score_request(request_data: ChatRequest) -> tuple[int, list[str], bool]:
    """Return (score, contributing signal labels, has_image)."""
    score = 0
    signals: list[str] = []

    if AUTO_TRIAGE.signals.message_count:
        message_count = len(request_data.messages)
        points = 0
        if message_count >= 7:
            points = 2
        elif message_count >= 3:
            points = 1
        if points:
            score += points
            signals.append(f"message_count:+{points}")

    if AUTO_TRIAGE.signals.input_size:
        estimated_tokens = _estimate_input_tokens(request_data)
        points = 0
        if estimated_tokens > 8000:
            points = 3
        elif estimated_tokens >= 2000:
            points = 2
        elif estimated_tokens >= 500:
            points = 1
        if points:
            score += points
            signals.append(f"input_size:+{points}")

    if AUTO_TRIAGE.signals.tool_use:
        tools = request_data.tools or []
        points = 0
        if tools:
            has_complex_tool = any(_is_complex_tool_schema(tool.input_schema) for tool in tools)
            if len(tools) >= 3 or has_complex_tool:
                points = 3
            else:
                points = 1
        if points:
            score += points
            signals.append(f"tool_use:+{points}")

    if AUTO_TRIAGE.signals.system_prompt:
        system_text = _system_text(request_data.system)
        system_length = len(system_text)
        points = 0
        if system_text and (_contains_structured_text(system_text) or system_length > 1000):
            points = 2
        elif system_length >= 200:
            points = 1
        if points:
            score += points
            signals.append(f"system_prompt:+{points}")

    if AUTO_TRIAGE.signals.output_constraints:
        has_stop_sequences = bool(request_data.stop_sequences)
        constrained_temp = (
            request_data.temperature is not None and request_data.temperature < 0.3
        )
        points = 0
        if has_stop_sequences and constrained_temp:
            points = 2
        elif has_stop_sequences or constrained_temp:
            points = 1
        if points:
            score += points
            signals.append(f"output_constraints:+{points}")

    has_image = False
    if AUTO_TRIAGE.signals.image_content:
        has_image = _has_image_content(request_data)
        if has_image:
            score += 3
            signals.append("image_content:+3")

    return score, signals, has_image


def triage_request(
    request_data: ChatRequest,
    *,
    profile: str | None = None,
    cheap_circuit_open: bool = False,
    budget_spend_pct: float | None = None,
) -> TriageDecision:
    """Select a model tier for proxy/auto requests."""
    score, signals, has_image = score_request(request_data)
    base_rank = _complexity_to_rank(score)
    selected_rank = base_rank

    adjustment_reasons: list[str] = []
    normalized_profile = (profile or "").strip().lower()

    if normalized_profile:
        ceiling_model = AUTO_TRIAGE.profile_ceiling.get(normalized_profile)
        ceiling_rank = _model_to_rank(ceiling_model)
        if ceiling_rank is not None and selected_rank > ceiling_rank:
            selected_rank = ceiling_rank
            adjustment_reasons.append(f"{normalized_profile}_profile_ceiling")

    if (
        AUTO_TRIAGE.budget_aware
        and budget_spend_pct is not None
        and budget_spend_pct >= AUTO_TRIAGE.budget_pressure_threshold
        and selected_rank > 0
    ):
        selected_rank -= 1
        adjustment_reasons.append("budget_pressure")

    # Image content requires a multimodal-capable tier (at least medium).
    if has_image and selected_rank < 1:
        selected_rank = 1
        adjustment_reasons.append("image_content_floor")

    if cheap_circuit_open and selected_rank == 0:
        selected_rank = 1
        adjustment_reasons.append("cheap_circuit_open")

    complexity = _rank_to_complexity(base_rank)
    ideal_model = _rank_to_model(base_rank)
    model_selected = _rank_to_model(selected_rank)

    return TriageDecision(
        score=score,
        complexity=complexity,
        signals=signals,
        ideal_model=ideal_model,
        model_selected=model_selected,
        capped=model_selected != ideal_model,
        capped_reason=adjustment_reasons[0] if adjustment_reasons else None,
    )
