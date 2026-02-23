"""Unit tests for auto-triage scoring and routing decisions."""

import src.triage as triage
from src.schemas import ChatRequest


def _high_complexity_request() -> ChatRequest:
    return ChatRequest(
        model="proxy/auto",
        messages=[{"role": "user", "content": "perform a structured analysis"}],
        system="Y" * 1200,
        tools=[
            {
                "name": "tool_a",
                "input_schema": {"type": "object", "properties": {"a": {"type": "string"}}},
            },
            {
                "name": "tool_b",
                "input_schema": {"type": "object", "properties": {"b": {"type": "string"}}},
            },
            {
                "name": "tool_c",
                "input_schema": {"type": "object", "properties": {"c": {"type": "string"}}},
            },
        ],
        stop_sequences=["\n\n"],
        temperature=0.0,
    )


def test_triage_low_defaults_to_cheap():
    req = ChatRequest(
        model="proxy/auto",
        messages=[{"role": "user", "content": "hello"}],
    )

    decision = triage.triage_request(req)

    assert decision.complexity == "low"
    assert decision.model_selected == triage.AUTO_TRIAGE.tier_map.low
    assert decision.capped is False


def test_triage_medium_for_multi_signal_request():
    req = ChatRequest(
        model="proxy/auto",
        messages=[
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "two"},
            {"role": "user", "content": "three"},
        ],
        system="S" * 300,
        stop_sequences=["END"],
    )

    decision = triage.triage_request(req)

    assert decision.score >= 3
    assert decision.complexity == "medium"
    assert decision.model_selected == triage.AUTO_TRIAGE.tier_map.medium


def test_triage_high_for_large_structured_request():
    decision = triage.triage_request(_high_complexity_request())

    assert decision.score >= 6
    assert decision.complexity == "high"
    assert decision.model_selected == triage.AUTO_TRIAGE.tier_map.high
    assert any(signal.startswith("tool_use:+3") for signal in decision.signals)


def test_triage_profile_ceiling_caps_high_request():
    decision = triage.triage_request(_high_complexity_request(), profile="staff")

    assert decision.complexity == "high"
    assert decision.model_selected == triage.AUTO_TRIAGE.tier_map.medium
    assert decision.capped is True
    assert decision.capped_reason == "staff_profile_ceiling"


def test_triage_budget_pressure_downgrades_one_tier():
    decision = triage.triage_request(
        _high_complexity_request(),
        profile="lead",
        budget_spend_pct=95.0,
    )

    assert decision.complexity == "high"
    assert decision.model_selected == triage.AUTO_TRIAGE.tier_map.medium
    assert decision.capped is True
    assert decision.capped_reason == "budget_pressure"


def test_triage_cheap_circuit_open_promotes_low_request():
    req = ChatRequest(
        model="proxy/auto",
        messages=[{"role": "user", "content": "hello"}],
    )

    decision = triage.triage_request(req, cheap_circuit_open=True)

    assert decision.complexity == "low"
    assert decision.model_selected == triage.AUTO_TRIAGE.tier_map.medium
    assert decision.capped is True
    assert decision.capped_reason == "cheap_circuit_open"
