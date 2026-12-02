"""Gemini LLM provider (Google AI Studio, REST API).

Lets ResumeForge use a cloud model when a local Ollama model is too large or slow
for the machine. Set in ``.env``::

    LLM_PROVIDER=gemini
    GEMINI_API_KEY=<key from https://aistudio.google.com>

``GEMINI_MODEL`` / ``GEMINI_EMBED_MODEL`` may name a model; when left empty the
provider asks the API which models this key can use and picks a Flash model for
generation and a Gemini embedding model for vectors. Model names change often, so
discovering them avoids breaking on a retired name.
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from app.ai.providers.base import LLMProvider
from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.core.logging import get_logger

T = TypeVar("T", bound=BaseModel)

logger = get_logger(__name__)

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
EMBEDDING_DIMENSION = 768  # matches the pgvector column used for every embedding

# Preference order when picking a model automatically (first match wins).
GENERATION_PREFERENCES = ("flash-lite", "flash")
EMBEDDING_PREFERENCES = ("gemini-embedding-001", "gemini-embedding", "text-embedding")
# Names Google has shut down; a .env that still has one is ignored and a current model is picked.
RETIRED_MODEL_PREFIXES = ("gemini-1.0", "gemini-1.5", "gemini-pro", "text-embedding-004", "embedding-001")


def _usable(configured_name: str) -> str:
    name = configured_name.strip().removeprefix("models/")
    return "" if not name or name.startswith(RETIRED_MODEL_PREFIXES) else name


def _version_key(model_name: str) -> tuple[float, str]:
    """Higher version numbers first: gemini-3.8-flash before gemini-2.5-flash."""
    match = re.search(r"(\d+(?:\.\d+)?)", model_name)
    return (float(match.group(1)) if match else 0.0, model_name)


class GeminiProvider(LLMProvider):
    """Gemini over the public REST API, using only ``httpx`` (no extra SDK)."""

    _discovered_generation_model: str | None = None
    _discovered_embedding_model: str | None = None

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.GEMINI_API_KEY
        if not self._api_key:
            logger.warning("gemini_api_key_missing", message="GEMINI_API_KEY is not set; Gemini calls will fail.")
        self._configured_model = _usable(settings.GEMINI_MODEL or "")
        self._configured_embed_model = _usable(settings.GEMINI_EMBED_MODEL or "")
        self._timeout = httpx.Timeout(connect=5.0, read=90.0, write=30.0, pool=5.0)

    # ------------------------------------------------------------------ HTTP helpers
    async def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._api_key:
            raise ExternalServiceError("GEMINI_API_KEY is not set")
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.request(
                    method, f"{API_ROOT}/{path}", json=body, headers={"x-goog-api-key": self._api_key}
                )
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Gemini request failed: {exc}") from exc
        if response.status_code >= 400:
            raise ExternalServiceError(f"Gemini returned {response.status_code}: {response.text[:300]}")
        return response.json()

    async def _available_models(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "models?pageSize=200")
        return list(data.get("models") or [])

    async def _generation_model(self) -> str:
        if self._configured_model:
            return self._configured_model
        if GeminiProvider._discovered_generation_model is None:
            models = [m for m in await self._available_models()
                      if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            names = [str(m.get("name", "")).removeprefix("models/") for m in models]
            stable = [n for n in names if "preview" not in n and "exp" not in n and "gemini" in n]
            chosen = None
            for preference in GENERATION_PREFERENCES:
                candidates = sorted((n for n in stable if preference in n), key=_version_key, reverse=True)
                if candidates:
                    chosen = candidates[0]
                    break
            if chosen is None and stable:
                chosen = sorted(stable, key=_version_key, reverse=True)[0]
            if chosen is None:
                raise ExternalServiceError("No Gemini generation model is available for this API key")
            GeminiProvider._discovered_generation_model = chosen
            logger.info("gemini_generation_model_selected", model=chosen)
        return GeminiProvider._discovered_generation_model

    async def _embedding_model(self) -> str:
        if self._configured_embed_model:
            return self._configured_embed_model
        if GeminiProvider._discovered_embedding_model is None:
            models = [m for m in await self._available_models()
                      if "embedContent" in (m.get("supportedGenerationMethods") or [])]
            names = [str(m.get("name", "")).removeprefix("models/") for m in models]
            chosen = next((n for p in EMBEDDING_PREFERENCES for n in names if p in n), names[0] if names else None)
            if chosen is None:
                raise ExternalServiceError("No Gemini embedding model is available for this API key")
            GeminiProvider._discovered_embedding_model = chosen
            logger.info("gemini_embedding_model_selected", model=chosen)
        return GeminiProvider._discovered_embedding_model

    # ------------------------------------------------------------------ LLMProvider
    async def _generate(self, prompt: str, system_prompt: str, want_json: bool) -> str:
        model = await self._generation_model()
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1},
        }
        if want_json:
            body["generationConfig"]["responseMimeType"] = "application/json"
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        data = await self._request("POST", f"models/{model}:generateContent", body)
        candidates = data.get("candidates") or []
        if not candidates:
            raise ExternalServiceError(f"Gemini returned no answer: {json.dumps(data)[:300]}")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(str(part.get("text", "")) for part in parts)

    async def complete(self, prompt: str, system_prompt: str = "") -> str:
        return await self._generate(prompt, system_prompt, want_json=False)

    async def extract_structured(self, prompt: str, schema: type[T], system_prompt: str = "") -> T:
        augmented_prompt = (
            f"{prompt}\n\nRespond ONLY with valid JSON conforming to this schema:\n"
            f"{json.dumps(schema.model_json_schema(), indent=2)}"
        )
        raw = await self._generate(augmented_prompt, system_prompt, want_json=True)
        raw = raw.strip()
        if raw.startswith("```"):  # tolerate a fenced answer
            raw = raw.strip("`").removeprefix("json").strip()
        return schema.model_validate_json(raw)

    async def embed(self, text: str) -> list[float]:
        model = await self._embedding_model()
        body = {
            "model": f"models/{model}",
            "content": {"parts": [{"text": text}]},
            "outputDimensionality": EMBEDDING_DIMENSION,
        }
        data = await self._request("POST", f"models/{model}:embedContent", body)
        values = list(((data.get("embedding") or {}).get("values")) or [])
        if not values:
            raise ExternalServiceError("Gemini returned an empty embedding")
        if len(values) < EMBEDDING_DIMENSION:
            values += [0.0] * (EMBEDDING_DIMENSION - len(values))
        return values[:EMBEDDING_DIMENSION]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(text) for text in texts]

    async def health_check(self) -> dict[str, Any]:
        try:
            model = await self._generation_model()
            return {"status": "ok", "provider": "gemini", "model": model}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "provider": "gemini", "message": str(exc)}
