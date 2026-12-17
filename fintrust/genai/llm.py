"""Thin Gemini wrapper. Every call site has a deterministic fallback, so the system stays
operable (and testable) when the model is unavailable or no API key is configured."""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import TypeVar

from pydantic import BaseModel

from ..config import get_settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _client():
    from google import genai

    return genai.Client(api_key=get_settings().google_api_key)


def gemini_enabled() -> bool:
    return get_settings().use_gemini


def generate_structured(system: str, prompt: str, schema: type[T]) -> T:
    if not gemini_enabled():
        raise LLMUnavailable("Gemini disabled (offline mode or no API key)")
    from google.genai import types

    try:
        resp = _client().models.generate_content(
            model=get_settings().gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system,
                temperature=0,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        )
        return schema.model_validate_json(resp.text)
    except Exception as exc:  # network, quota, schema violations
        log.warning("Gemini structured generation failed: %s", exc)
        raise LLMUnavailable(str(exc)) from exc


def generate_text(system: str, prompt: str) -> str:
    if not gemini_enabled():
        raise LLMUnavailable("Gemini disabled (offline mode or no API key)")
    from google.genai import types

    try:
        resp = _client().models.generate_content(
            model=get_settings().gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system, temperature=0),
        )
        if not resp.text:
            raise LLMUnavailable("empty response")
        return resp.text.strip()
    except LLMUnavailable:
        raise
    except Exception as exc:
        log.warning("Gemini text generation failed: %s", exc)
        raise LLMUnavailable(str(exc)) from exc


def embed(texts: list[str]) -> list[list[float]]:
    if not gemini_enabled():
        raise LLMUnavailable("Gemini disabled (offline mode or no API key)")
    try:
        resp = _client().models.embed_content(model=get_settings().embedding_model, contents=texts)
        return [e.values for e in resp.embeddings]
    except Exception as exc:
        log.warning("Gemini embedding failed: %s", exc)
        raise LLMUnavailable(str(exc)) from exc
