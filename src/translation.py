"""Anthropic <-> OpenAI format converters.

Three core functions:
  - anthropic_to_openai_request()  — convert request format
  - openai_to_anthropic_response() — convert non-streaming response
  - openai_stream_to_anthropic_events() — convert streaming SSE chunks
"""

import json
import logging
import uuid
from typing import Any, AsyncIterator

logger = logging.getLogger("proxy.translation")


# ── Request translation ──────────────────────────────────────────────


def anthropic_to_openai_request(
    payload: dict[str, Any], openrouter_model: str
) -> dict[str, Any]:
    """Convert an Anthropic Messages API request to OpenAI Chat format."""
    messages: list[dict[str, Any]] = []

    # System prompt -> first system message
    system = payload.get("system")
    if system:
        if isinstance(system, str):
            messages.append({"role": "system", "content": system})
        elif isinstance(system, list):
            # list of {type: "text", text: ...} blocks
            text = "\n\n".join(
                b["text"] for b in system if b.get("type") == "text"
            )
            if text:
                messages.append({"role": "system", "content": text})

    # Convert each message
    for msg in payload.get("messages", []):
        role = msg["role"]
        content = msg["content"]

        if role == "user":
            messages.append(_convert_user_message(msg))
        elif role == "assistant":
            messages.append(_convert_assistant_message(msg))

    # Build the OpenAI request
    result: dict[str, Any] = {
        "model": openrouter_model,
        "messages": messages,
    }

    # Optional fields
    if "max_tokens" in payload:
        result["max_tokens"] = payload["max_tokens"]
    if "temperature" in payload:
        result["temperature"] = payload["temperature"]
    if "top_p" in payload:
        result["top_p"] = payload["top_p"]
    if "stop_sequences" in payload:
        result["stop"] = payload["stop_sequences"]
    if payload.get("stream"):
        result["stream"] = True

    # Tools
    if "tools" in payload and payload["tools"]:
        result["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("input_schema", {}),
                },
            }
            for t in payload["tools"]
        ]

    # Tool choice
    tc = payload.get("tool_choice")
    if tc:
        if isinstance(tc, dict):
            tc_type = tc.get("type")
            if tc_type == "auto":
                result["tool_choice"] = "auto"
            elif tc_type == "any":
                result["tool_choice"] = "required"
            elif tc_type == "tool":
                result["tool_choice"] = {
                    "type": "function",
                    "function": {"name": tc["name"]},
                }

    return result


def _convert_user_message(msg: dict[str, Any]) -> dict[str, Any]:
    """Convert a user message, handling tool_result blocks."""
    content = msg["content"]

    if isinstance(content, str):
        return {"role": "user", "content": content}

    # It's a list of blocks — may include tool_result blocks
    # Split into regular content and tool results
    text_parts: list[str] = []
    tool_messages: list[dict[str, Any]] = []

    for block in content:
        btype = block.get("type", "text")
        if btype == "text":
            text_parts.append(block.get("text", ""))
        elif btype == "tool_result":
            # Extract content from tool_result
            tr_content = block.get("content", "")
            if isinstance(tr_content, list):
                tr_content = "\n".join(
                    b.get("text", "") for b in tr_content if b.get("type") == "text"
                )
            tool_messages.append({
                "role": "tool",
                "tool_call_id": block["tool_use_id"],
                "content": str(tr_content),
            })

    # If there are only tool results, return them as separate messages
    # The caller will need to handle this — we return a list marker
    if tool_messages and not text_parts:
        # Return a sentinel so the parent can flatten
        return {"_tool_messages": tool_messages}
    elif tool_messages:
        # Mix of text and tool results — text first, then tool results
        return {
            "_mixed": True,
            "_text": {"role": "user", "content": "\n".join(text_parts)},
            "_tool_messages": tool_messages,
        }
    else:
        return {"role": "user", "content": "\n".join(text_parts)}


def _convert_assistant_message(msg: dict[str, Any]) -> dict[str, Any]:
    """Convert an assistant message, handling tool_use blocks."""
    content = msg["content"]

    if isinstance(content, str):
        return {"role": "assistant", "content": content}

    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []

    for block in content:
        btype = block.get("type", "text")
        if btype == "text":
            text_parts.append(block.get("text", ""))
        elif btype == "tool_use":
            tool_calls.append({
                "id": block["id"],
                "type": "function",
                "function": {
                    "name": block["name"],
                    "arguments": json.dumps(block.get("input", {})),
                },
            })

    result: dict[str, Any] = {"role": "assistant"}
    result["content"] = "\n".join(text_parts) if text_parts else None
    if tool_calls:
        result["tool_calls"] = tool_calls
    return result


def _flatten_messages(raw_messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten sentinel messages from _convert_user_message."""
    result: list[dict[str, Any]] = []
    for msg in raw_messages:
        if "_tool_messages" in msg and "_mixed" not in msg:
            result.extend(msg["_tool_messages"])
        elif "_mixed" in msg:
            result.append(msg["_text"])
            result.extend(msg["_tool_messages"])
        else:
            result.append(msg)
    return result


# Patch anthropic_to_openai_request to use flattening
_original_a2o = anthropic_to_openai_request


def anthropic_to_openai_request(
    payload: dict[str, Any], openrouter_model: str
) -> dict[str, Any]:
    result = _original_a2o(payload, openrouter_model)
    result["messages"] = _flatten_messages(result["messages"])
    return result


# ── Response translation ─────────────────────────────────────────────


def openai_to_anthropic_response(
    openai_resp: dict[str, Any], original_model: str
) -> dict[str, Any]:
    """Convert an OpenAI Chat Completion response to Anthropic format."""
    choice = openai_resp.get("choices", [{}])[0]
    message = choice.get("message", {})

    content: list[dict[str, Any]] = []

    # Text content
    text = message.get("content")
    if text:
        content.append({"type": "text", "text": text})

    # Tool calls
    for tc in message.get("tool_calls", []):
        fn = tc.get("function", {})
        args_str = fn.get("arguments", "{}")
        try:
            args = json.loads(args_str)
        except (json.JSONDecodeError, TypeError):
            args = {"_raw": args_str}

        content.append({
            "type": "tool_use",
            "id": tc.get("id", f"toolu_{uuid.uuid4().hex[:24]}"),
            "name": fn.get("name", ""),
            "input": args,
        })

    # Stop reason mapping
    finish = choice.get("finish_reason", "stop")
    stop_reason_map = {
        "stop": "end_turn",
        "tool_calls": "tool_use",
        "length": "max_tokens",
        "content_filter": "end_turn",
    }
    stop_reason = stop_reason_map.get(finish, "end_turn")

    # Usage
    usage_raw = openai_resp.get("usage", {})
    usage = {
        "input_tokens": usage_raw.get("prompt_tokens", 0),
        "output_tokens": usage_raw.get("completion_tokens", 0),
    }

    return {
        "id": openai_resp.get("id", f"msg_{uuid.uuid4().hex[:24]}"),
        "type": "message",
        "role": "assistant",
        "model": original_model,
        "content": content if content else [{"type": "text", "text": ""}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage,
    }


# ── Streaming translation ────────────────────────────────────────────


async def openai_stream_to_anthropic_events(
    raw_stream: AsyncIterator[bytes],
    original_model: str,
) -> AsyncIterator[str]:
    """Convert OpenAI SSE stream chunks to Anthropic SSE events.

    Yields fully formatted SSE lines (event: ...\ndata: ...\n\n).
    """
    buffer = ""
    msg_id = f"msg_{uuid.uuid4().hex[:24]}"
    started = False
    block_index = 0
    current_block_type: str | None = None  # "text" or "tool_use"
    # Track tool call state per index
    tool_calls: dict[int, dict[str, Any]] = {}
    input_tokens = 0
    output_tokens = 0

    async for raw_chunk in raw_stream:
        buffer += raw_chunk.decode("utf-8", errors="replace")

        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()

            if not line:
                continue
            if line.startswith(":"):
                continue  # SSE comment
            if line == "data: [DONE]":
                # Close any open block
                if current_block_type is not None:
                    yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
                # message_delta with stop reason
                yield _sse("message_delta", {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": {"output_tokens": output_tokens},
                })
                yield _sse("message_stop", {"type": "message_stop"})
                return

            if not line.startswith("data: "):
                continue

            try:
                data = json.loads(line[6:])
            except json.JSONDecodeError:
                continue

            # Extract usage if present
            if "usage" in data:
                u = data["usage"]
                input_tokens = u.get("prompt_tokens", input_tokens)
                output_tokens = u.get("completion_tokens", output_tokens)

            # Emit message_start on first chunk
            if not started:
                started = True
                yield _sse("message_start", {
                    "type": "message_start",
                    "message": {
                        "id": msg_id,
                        "type": "message",
                        "role": "assistant",
                        "model": original_model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": input_tokens, "output_tokens": 0},
                    },
                })

            choice = (data.get("choices") or [{}])[0]
            delta = choice.get("delta", {})
            finish = choice.get("finish_reason")

            # Handle text content delta
            text_chunk = delta.get("content")
            if text_chunk:
                if current_block_type != "text":
                    # Close previous block if any
                    if current_block_type is not None:
                        yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
                        block_index += 1
                    current_block_type = "text"
                    yield _sse("content_block_start", {
                        "type": "content_block_start",
                        "index": block_index,
                        "content_block": {"type": "text", "text": ""},
                    })
                yield _sse("content_block_delta", {
                    "type": "content_block_delta",
                    "index": block_index,
                    "delta": {"type": "text_delta", "text": text_chunk},
                })

            # Handle tool call deltas
            tc_deltas = delta.get("tool_calls", [])
            for tc in tc_deltas:
                tc_idx = tc.get("index", 0)

                if tc_idx not in tool_calls:
                    # New tool call — close previous block, start new one
                    if current_block_type is not None:
                        yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
                        block_index += 1
                    current_block_type = "tool_use"

                    tc_id = tc.get("id", f"toolu_{uuid.uuid4().hex[:24]}")
                    tc_name = tc.get("function", {}).get("name", "")
                    tool_calls[tc_idx] = {"id": tc_id, "name": tc_name, "args": ""}

                    yield _sse("content_block_start", {
                        "type": "content_block_start",
                        "index": block_index,
                        "content_block": {
                            "type": "tool_use",
                            "id": tc_id,
                            "name": tc_name,
                            "input": {},
                        },
                    })

                # Accumulate argument fragments
                arg_chunk = tc.get("function", {}).get("arguments", "")
                if arg_chunk:
                    tool_calls[tc_idx]["args"] += arg_chunk
                    yield _sse("content_block_delta", {
                        "type": "content_block_delta",
                        "index": block_index,
                        "delta": {
                            "type": "input_json_delta",
                            "partial_json": arg_chunk,
                        },
                    })

            # Handle finish_reason for tool_calls
            if finish == "tool_calls":
                if current_block_type is not None:
                    yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
                yield _sse("message_delta", {
                    "type": "message_delta",
                    "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                    "usage": {"output_tokens": output_tokens},
                })
                yield _sse("message_stop", {"type": "message_stop"})
                return

    # If we reach here without [DONE], still close out
    if started:
        if current_block_type is not None:
            yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
        yield _sse("message_delta", {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": output_tokens},
        })
        yield _sse("message_stop", {"type": "message_stop"})


def _sse(event: str, data: dict[str, Any]) -> str:
    """Format a single SSE event."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"
