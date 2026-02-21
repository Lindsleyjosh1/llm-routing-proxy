"""Pydantic models for the Anthropic Messages API.

Full-fidelity types with discriminated unions for content blocks.
"""

from __future__ import annotations

from typing import Any, Literal, Union

from pydantic import BaseModel, Field


# ── Content blocks (request) ─────────────────────────────────────────

class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolUseBlock(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str
    name: str
    input: dict[str, Any]


class ToolResultBlock(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    tool_use_id: str
    content: Union[str, list[TextBlock]] = ""
    is_error: bool = False


class ImageBlock(BaseModel):
    type: Literal["image"] = "image"
    source: dict[str, Any]


ContentBlock = Union[TextBlock, ToolUseBlock, ToolResultBlock, ImageBlock]


# ── Messages ─────────────────────────────────────────────────────────

class Message(BaseModel):
    role: str
    content: Union[str, list[ContentBlock]]

    model_config = {"extra": "allow"}


# ── System prompt blocks ────────────────────────────────────────────

class SystemBlock(BaseModel):
    type: str = "text"
    text: str

    model_config = {"extra": "allow"}


# ── Tool definitions ─────────────────────────────────────────────────

class ToolDefinition(BaseModel):
    name: str
    description: str | None = None
    input_schema: dict[str, Any]

    model_config = {"extra": "allow"}


# ── Tool choice ──────────────────────────────────────────────────────

class ToolChoiceAuto(BaseModel):
    type: Literal["auto"] = "auto"


class ToolChoiceAny(BaseModel):
    type: Literal["any"] = "any"


class ToolChoiceTool(BaseModel):
    type: Literal["tool"] = "tool"
    name: str


ToolChoice = Union[ToolChoiceAuto, ToolChoiceAny, ToolChoiceTool]


# ── Chat request ─────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    model: str
    messages: list[Message]
    system: Union[str, list[SystemBlock], None] = None
    max_tokens: int = 4096
    temperature: float | None = None
    stream: bool | None = False
    tools: list[ToolDefinition] | None = None
    tool_choice: ToolChoice | dict[str, Any] | None = None
    stop_sequences: list[str] | None = None
    top_p: float | None = None
    top_k: int | None = None

    model_config = {"extra": "allow"}


# ── Response content blocks ─────────────────────────────────────────

class ResponseTextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ResponseToolUseBlock(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str
    name: str
    input: dict[str, Any]


ResponseContentBlock = Union[ResponseTextBlock, ResponseToolUseBlock]


# ── Response ─────────────────────────────────────────────────────────

class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0

    model_config = {"extra": "allow"}


class ChatResponse(BaseModel):
    id: str
    type: str = "message"
    role: str = "assistant"
    model: str
    content: list[ResponseContentBlock]
    stop_reason: str | None = None
    stop_sequence: str | None = None
    usage: Usage

    model_config = {"extra": "allow"}
