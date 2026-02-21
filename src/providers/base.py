"""Abstract provider interface."""

from abc import ABC, abstractmethod
from typing import Any

from src.schemas import ChatRequest


class BaseProvider(ABC):
    @abstractmethod
    async def call(
        self, request_data: ChatRequest, *, stream: bool = False
    ) -> Any:
        """Send a chat request and return the response.

        If stream=True, return an async iterator of SSE chunks.
        If stream=False, return a parsed response dict.
        """
        ...
