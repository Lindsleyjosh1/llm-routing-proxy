"""OpenRouter provider — translates between Anthropic and OpenAI formats."""

import logging
from typing import Any, AsyncIterator

import httpx
from fastapi.responses import StreamingResponse

from src.config import OPENROUTER, OPENROUTER_API_KEY, resolve_openrouter_model
from src.providers.base import BaseProvider
from src.schemas import ChatRequest
from src.translation import (
    anthropic_to_openai_request,
    openai_stream_to_anthropic_events,
    openai_to_anthropic_response,
)

logger = logging.getLogger("proxy.openrouter")


class OpenRouterProvider(BaseProvider):
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def call(
        self,
        request_data: ChatRequest,
        *,
        stream: bool = False,
        api_key: str | None = None,
    ) -> Any:
        key = api_key or OPENROUTER_API_KEY
        openrouter_model = resolve_openrouter_model(request_data.model)
        original_model = request_data.model

        logger.info(
            "OpenRouter call: original_model=%s resolved_model=%s stream=%s",
            original_model,
            openrouter_model,
            stream,
        )

        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": OPENROUTER.app_url or "",
            "X-Title": OPENROUTER.app_name or "llm-routing-proxy",
        }

        # Translate to OpenAI format
        payload = request_data.model_dump(exclude_none=True)
        openai_payload = anthropic_to_openai_request(payload, openrouter_model)
        openai_payload["stream"] = stream

        url = f"{OPENROUTER.base_url}/v1/chat/completions"

        if stream:
            return await self._stream(url, headers, openai_payload, original_model)
        else:
            return await self._non_stream(url, headers, openai_payload, original_model)

    async def _non_stream(
        self, url: str, headers: dict, payload: dict, original_model: str
    ) -> dict:
        response = await self._client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        openai_resp = response.json()
        return openai_to_anthropic_response(openai_resp, original_model)

    async def _stream(
        self, url: str, headers: dict, payload: dict, original_model: str
    ) -> StreamingResponse:
        async def generate():
            async with self._client.stream(
                "POST", url, headers=headers, json=payload
            ) as response:
                response.raise_for_status()

                async def raw_chunks() -> AsyncIterator[bytes]:
                    async for chunk in response.aiter_raw():
                        yield chunk

                async for sse_event in openai_stream_to_anthropic_events(
                    raw_chunks(), original_model
                ):
                    yield sse_event.encode("utf-8")

        return StreamingResponse(generate(), media_type="text/event-stream")

    async def call_non_streaming(
        self, request_data: ChatRequest, *, api_key: str | None = None
    ) -> dict:
        """Convenience method — always non-streaming (used by quality gate)."""
        return await self.call(request_data, stream=False, api_key=api_key)
