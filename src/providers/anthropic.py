"""Anthropic provider — direct pass-through proxy."""

import logging
from typing import Any

import httpx
from fastapi.responses import StreamingResponse

from src.config import ANTHROPIC, ANTHROPIC_API_KEY
from src.providers.base import BaseProvider
from src.schemas import ChatRequest

logger = logging.getLogger("proxy.anthropic")


class AnthropicProvider(BaseProvider):
    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def call(
        self,
        request_data: ChatRequest,
        *,
        stream: bool = False,
        api_key: str | None = None,
    ) -> Any:
        url = f"{ANTHROPIC.base_url}/v1/messages"
        key = api_key or ANTHROPIC_API_KEY

        logger.info("Anthropic call: model=%s stream=%s", request_data.model, stream)

        headers = {
            "x-api-key": key,
            "anthropic-version": ANTHROPIC.api_version or "2023-06-01",
            "content-type": "application/json",
        }

        # Build payload — strip proxy/ prefix from model name
        payload = request_data.model_dump(exclude_none=True)
        payload["model"] = payload["model"].removeprefix("proxy/")

        # Ensure stream matches what the caller wants
        payload["stream"] = stream

        if stream:
            return await self._stream(url, headers, payload)
        else:
            return await self._non_stream(url, headers, payload)

    async def _non_stream(
        self, url: str, headers: dict, payload: dict
    ) -> dict:
        response = await self._client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        return response.json()

    async def _stream(
        self, url: str, headers: dict, payload: dict
    ) -> StreamingResponse:
        async def generate():
            async with self._client.stream(
                "POST", url, headers=headers, json=payload
            ) as response:
                response.raise_for_status()
                async for chunk in response.aiter_raw():
                    yield chunk

        return StreamingResponse(generate(), media_type="text/event-stream")
