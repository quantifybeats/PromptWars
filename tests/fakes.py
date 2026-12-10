"""Test doubles: a fake Gemini model (ADK ``BaseLlm``) with scripted behaviour."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import Field


class FakeGemini(BaseLlm):
    """Returns ``reply`` (or raises ``errors`` in order, then replies). Records every request."""

    reply: str = '{"summary": "Fake Gemini: dispatch explained."}'
    errors: list[BaseException] = Field(default_factory=list)
    requests: list[LlmRequest] = Field(default_factory=list)
    hang_seconds: float = 0.0

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        self.requests.append(llm_request)
        if self.hang_seconds:
            await asyncio.sleep(self.hang_seconds)
        if self.errors:
            raise self.errors.pop(0)
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=self.reply)]))

    def prompt_text(self, i: int = -1) -> str:
        req = self.requests[i]
        return "\n".join(p.text or "" for c in req.contents for p in (c.parts or []))

    def system_text(self, i: int = -1) -> str:
        cfg = self.requests[i].config
        return str(cfg.system_instruction) if cfg and cfg.system_instruction else ""
