"""Live Gemini model for ADK, pinned to the Gemini Developer API (AI Studio key), not Vertex AI.

``GuardedLlm`` (app/agents/llm.py) is the only retry layer: the SDK's own HTTP retries are switched
off with ``HttpRetryOptions(attempts=1)``, which also disables google-genai's implicit reconnect
loop (it only runs when no retry options are set).
"""

from __future__ import annotations

import os

from google.adk.models.base_llm import BaseLlm
from google.adk.models.google_llm import Gemini
from google.genai import types

from app.config import Settings

_VERTEX_ENV_VARS = ("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE")


def build_gemini(settings: Settings) -> BaseLlm:
    """ADK ``Gemini`` for AI Studio: key from settings, model from settings, no SDK-level retries."""
    if settings.google_api_key is None:
        raise ValueError("GOOGLE_API_KEY is required for live Gemini")
    enabled = [v for v in _VERTEX_ENV_VARS if os.environ.get(v, "").strip().lower() in {"1", "true"}]
    if enabled:
        raise ValueError(f"{', '.join(enabled)} must be FALSE: ReliefSwarm uses AI Studio, not Vertex AI")
    timeout_ms = int(settings.llm_timeout_seconds * 1000)
    return Gemini(
        model=settings.gemini_model,
        retry_options=types.HttpRetryOptions(attempts=1),
        # client_kwargs is excluded from repr/serialisation by ADK, so the key never shows up in logs.
        client_kwargs={
            "api_key": settings.google_api_key.get_secret_value(),
            "vertexai": False,
            "http_options": types.HttpOptions(timeout=timeout_ms),
        },
    )
