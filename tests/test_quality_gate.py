"""Tests for quality gate scoring and stream simulation."""

import asyncio
import json
import pytest
from src.quality_gate import score_response, simulate_stream


class TestScoreResponse:
    def test_clean_text_response(self):
        resp = {
            "content": [{"type": "text", "text": "Here is the answer to your question."}]
        }
        score, issues = score_response(resp)
        assert score == 1.0
        assert issues == []

    def test_empty_content(self):
        resp = {"content": []}
        score, issues = score_response(resp)
        assert score == 0.0
        assert "empty_content" in issues

    def test_xml_hallucination(self):
        resp = {
            "content": [{"type": "text", "text": "Sure! <tool_call>read_file</tool_call>"}]
        }
        score, issues = score_response(resp)
        assert score < 0.5
        assert "hallucinated_xml_tags" in issues

    def test_invoke_xml_hallucination(self):
        resp = {
            "content": [{"type": "text", "text": '<invoke name="bash">ls</invoke>'}]
        }
        score, issues = score_response(resp)
        assert "hallucinated_xml_tags" in issues

    def test_anthropic_xml_hallucination(self):
        resp = {
            "content": [
                {"type": "text", "text": '<antml_invoke name="test">data</antml_invoke>'}
            ]
        }
        score, issues = score_response(resp)
        assert "hallucinated_anthropic_xml" in issues

    def test_too_short(self):
        resp = {"content": [{"type": "text", "text": "Ok"}]}
        score, issues = score_response(resp)
        assert score < 1.0
        assert "too_short" in issues

    def test_valid_tool_use(self):
        resp = {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_123",
                    "name": "read_file",
                    "input": {"path": "/tmp/test.py"},
                }
            ]
        }
        score, issues = score_response(resp)
        assert score == 1.0
        assert issues == []

    def test_tool_use_missing_id(self):
        resp = {
            "content": [
                {"type": "tool_use", "id": "", "name": "read_file", "input": {}}
            ]
        }
        score, issues = score_response(resp)
        assert "tool_use_missing_id" in issues

    def test_tool_use_missing_name(self):
        resp = {
            "content": [
                {"type": "tool_use", "id": "toolu_123", "name": "", "input": {}}
            ]
        }
        score, issues = score_response(resp)
        assert "tool_use_missing_name" in issues

    def test_tool_use_input_not_dict(self):
        resp = {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_123",
                    "name": "test",
                    "input": "not a dict",
                }
            ]
        }
        score, issues = score_response(resp)
        assert "tool_use_input_not_dict" in issues

    def test_mixed_text_and_tool_use(self):
        resp = {
            "content": [
                {"type": "text", "text": "Let me check that file."},
                {
                    "type": "tool_use",
                    "id": "toolu_abc",
                    "name": "read_file",
                    "input": {"path": "/test"},
                },
            ]
        }
        score, issues = score_response(resp)
        assert score == 1.0


class TestSimulateStream:
    @pytest.mark.asyncio
    async def test_text_only(self):
        resp = {
            "id": "msg_test",
            "role": "assistant",
            "model": "test-model",
            "content": [{"type": "text", "text": "Hello world"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "output_tokens": 2},
        }
        events = []
        async for event in simulate_stream(resp):
            events.append(event)

        # Parse events
        parsed = [_parse_sse(e) for e in events]
        event_types = [p[0] for p in parsed]

        assert "message_start" in event_types
        assert "content_block_start" in event_types
        assert "content_block_delta" in event_types
        assert "content_block_stop" in event_types
        assert "message_delta" in event_types
        assert "message_stop" in event_types

        # Reconstruct text from deltas
        text = ""
        for etype, data in parsed:
            if etype == "content_block_delta" and data["delta"]["type"] == "text_delta":
                text += data["delta"]["text"]
        assert text == "Hello world"

    @pytest.mark.asyncio
    async def test_tool_use_only(self):
        resp = {
            "id": "msg_test",
            "role": "assistant",
            "model": "test-model",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_123",
                    "name": "bash",
                    "input": {"command": "ls -la"},
                }
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        events = []
        async for event in simulate_stream(resp):
            events.append(event)

        parsed = [_parse_sse(e) for e in events]

        # Check content_block_start has tool_use type
        starts = [p for p in parsed if p[0] == "content_block_start"]
        assert len(starts) == 1
        assert starts[0][1]["content_block"]["type"] == "tool_use"
        assert starts[0][1]["content_block"]["id"] == "toolu_123"
        assert starts[0][1]["content_block"]["name"] == "bash"

        # Reconstruct input JSON from deltas
        json_parts = ""
        for etype, data in parsed:
            if etype == "content_block_delta" and data["delta"]["type"] == "input_json_delta":
                json_parts += data["delta"]["partial_json"]
        assert json.loads(json_parts) == {"command": "ls -la"}

    @pytest.mark.asyncio
    async def test_mixed_content(self):
        resp = {
            "id": "msg_mixed",
            "role": "assistant",
            "model": "test-model",
            "content": [
                {"type": "text", "text": "I'll run that command."},
                {
                    "type": "tool_use",
                    "id": "toolu_xyz",
                    "name": "bash",
                    "input": {"command": "pwd"},
                },
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 15, "output_tokens": 8},
        }
        events = []
        async for event in simulate_stream(resp):
            events.append(event)

        parsed = [_parse_sse(e) for e in events]

        # Should have 2 content_block_start events
        starts = [p for p in parsed if p[0] == "content_block_start"]
        assert len(starts) == 2
        assert starts[0][1]["content_block"]["type"] == "text"
        assert starts[1][1]["content_block"]["type"] == "tool_use"

        # Should have 2 content_block_stop events
        stops = [p for p in parsed if p[0] == "content_block_stop"]
        assert len(stops) == 2


def _parse_sse(raw: str) -> tuple[str, dict]:
    """Parse an SSE event string into (event_type, data_dict)."""
    lines = raw.strip().split("\n")
    event_type = ""
    data = {}
    for line in lines:
        if line.startswith("event: "):
            event_type = line[7:]
        elif line.startswith("data: "):
            data = json.loads(line[6:])
    return event_type, data
