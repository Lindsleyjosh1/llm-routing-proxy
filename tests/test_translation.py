"""Unit tests for Anthropic <-> OpenAI format conversion."""

import json
import pytest
from src.translation import (
    anthropic_to_openai_request,
    openai_to_anthropic_response,
)


# ── anthropic_to_openai_request ──────────────────────────────────────


class TestAnthropicToOpenAI:
    def test_simple_text_message(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hello"}],
            "max_tokens": 100,
        }
        result = anthropic_to_openai_request(payload, "anthropic/claude-3-haiku")
        assert result["model"] == "anthropic/claude-3-haiku"
        assert result["messages"] == [{"role": "user", "content": "Hello"}]
        assert result["max_tokens"] == 100

    def test_system_prompt_string(self):
        payload = {
            "model": "proxy/haiku",
            "system": "You are helpful.",
            "messages": [{"role": "user", "content": "Hi"}],
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["messages"][0] == {"role": "system", "content": "You are helpful."}
        assert result["messages"][1] == {"role": "user", "content": "Hi"}

    def test_system_prompt_blocks(self):
        payload = {
            "model": "proxy/haiku",
            "system": [
                {"type": "text", "text": "Part 1"},
                {"type": "text", "text": "Part 2"},
            ],
            "messages": [{"role": "user", "content": "Hi"}],
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["messages"][0]["content"] == "Part 1\n\nPart 2"

    def test_text_blocks_in_user_message(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Hello"},
                        {"type": "text", "text": "World"},
                    ],
                }
            ],
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["messages"][0]["content"] == "Hello\nWorld"

    def test_assistant_tool_use(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "Let me check."},
                        {
                            "type": "tool_use",
                            "id": "toolu_123",
                            "name": "read_file",
                            "input": {"path": "/tmp/test.py"},
                        },
                    ],
                }
            ],
        }
        result = anthropic_to_openai_request(payload, "model")
        msg = result["messages"][0]
        assert msg["role"] == "assistant"
        assert msg["content"] == "Let me check."
        assert len(msg["tool_calls"]) == 1
        tc = msg["tool_calls"][0]
        assert tc["id"] == "toolu_123"
        assert tc["function"]["name"] == "read_file"
        assert json.loads(tc["function"]["arguments"]) == {"path": "/tmp/test.py"}

    def test_user_tool_result(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "toolu_123",
                            "content": "file contents here",
                        }
                    ],
                }
            ],
        }
        result = anthropic_to_openai_request(payload, "model")
        msg = result["messages"][0]
        assert msg["role"] == "tool"
        assert msg["tool_call_id"] == "toolu_123"
        assert msg["content"] == "file contents here"

    def test_tools_conversion(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hi"}],
            "tools": [
                {
                    "name": "read_file",
                    "description": "Read a file",
                    "input_schema": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                }
            ],
        }
        result = anthropic_to_openai_request(payload, "model")
        assert len(result["tools"]) == 1
        tool = result["tools"][0]
        assert tool["type"] == "function"
        assert tool["function"]["name"] == "read_file"
        assert tool["function"]["parameters"]["type"] == "object"

    def test_tool_choice_auto(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hi"}],
            "tool_choice": {"type": "auto"},
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["tool_choice"] == "auto"

    def test_tool_choice_any(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hi"}],
            "tool_choice": {"type": "any"},
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["tool_choice"] == "required"

    def test_tool_choice_specific(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hi"}],
            "tool_choice": {"type": "tool", "name": "read_file"},
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["tool_choice"] == {
            "type": "function",
            "function": {"name": "read_file"},
        }

    def test_temperature_and_top_p(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hi"}],
            "temperature": 0.5,
            "top_p": 0.9,
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["temperature"] == 0.5
        assert result["top_p"] == 0.9

    def test_stop_sequences(self):
        payload = {
            "model": "proxy/haiku",
            "messages": [{"role": "user", "content": "Hi"}],
            "stop_sequences": ["END", "STOP"],
        }
        result = anthropic_to_openai_request(payload, "model")
        assert result["stop"] == ["END", "STOP"]

    def test_assistant_tool_use_no_text(self):
        """Assistant message with only tool calls and no text content."""
        payload = {
            "model": "proxy/haiku",
            "messages": [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_abc",
                            "name": "bash",
                            "input": {"command": "ls"},
                        },
                    ],
                }
            ],
        }
        result = anthropic_to_openai_request(payload, "model")
        msg = result["messages"][0]
        assert msg["content"] is None
        assert len(msg["tool_calls"]) == 1


# ── openai_to_anthropic_response ─────────────────────────────────────


class TestOpenAIToAnthropic:
    def test_text_response(self):
        openai_resp = {
            "id": "chatcmpl-123",
            "choices": [
                {
                    "message": {"role": "assistant", "content": "Hello!"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        result = openai_to_anthropic_response(openai_resp, "proxy/haiku")
        assert result["type"] == "message"
        assert result["role"] == "assistant"
        assert result["model"] == "proxy/haiku"
        assert result["content"] == [{"type": "text", "text": "Hello!"}]
        assert result["stop_reason"] == "end_turn"
        assert result["usage"] == {"input_tokens": 10, "output_tokens": 5}

    def test_tool_call_response(self):
        openai_resp = {
            "id": "chatcmpl-456",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_abc",
                                "type": "function",
                                "function": {
                                    "name": "read_file",
                                    "arguments": '{"path": "/tmp/test.py"}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }
        result = openai_to_anthropic_response(openai_resp, "proxy/haiku")
        assert result["stop_reason"] == "tool_use"
        assert len(result["content"]) == 1
        tc = result["content"][0]
        assert tc["type"] == "tool_use"
        assert tc["id"] == "call_abc"
        assert tc["name"] == "read_file"
        assert tc["input"] == {"path": "/tmp/test.py"}

    def test_mixed_text_and_tool_calls(self):
        openai_resp = {
            "id": "chatcmpl-789",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Let me read that file.",
                        "tool_calls": [
                            {
                                "id": "call_xyz",
                                "type": "function",
                                "function": {
                                    "name": "bash",
                                    "arguments": '{"command": "ls"}',
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 15, "completion_tokens": 8},
        }
        result = openai_to_anthropic_response(openai_resp, "proxy/haiku")
        assert len(result["content"]) == 2
        assert result["content"][0]["type"] == "text"
        assert result["content"][1]["type"] == "tool_use"

    def test_length_stop_reason(self):
        openai_resp = {
            "id": "chatcmpl-len",
            "choices": [
                {
                    "message": {"role": "assistant", "content": "Truncat..."},
                    "finish_reason": "length",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 100},
        }
        result = openai_to_anthropic_response(openai_resp, "proxy/haiku")
        assert result["stop_reason"] == "max_tokens"

    def test_null_content_tool_only(self):
        """When content is null and only tool_calls exist."""
        openai_resp = {
            "id": "chatcmpl-null",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "search",
                                    "arguments": "{}",
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        }
        result = openai_to_anthropic_response(openai_resp, "proxy/haiku")
        # Should have tool_use but no text block
        assert all(b["type"] == "tool_use" for b in result["content"])

    def test_invalid_json_arguments(self):
        """Malformed function arguments should not crash."""
        openai_resp = {
            "id": "chatcmpl-bad",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_bad",
                                "type": "function",
                                "function": {
                                    "name": "test",
                                    "arguments": "not json at all",
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        }
        result = openai_to_anthropic_response(openai_resp, "proxy/haiku")
        tc = result["content"][0]
        assert tc["input"] == {"_raw": "not json at all"}
