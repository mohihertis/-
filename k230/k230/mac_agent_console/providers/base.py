#!/usr/bin/env python3
"""Base model-provider abstractions used by API v2 refactor."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Optional

from ..errors import AppError


@dataclass(frozen=True)
class ModelGenerationRequest:
    prompt: str
    max_new_tokens: int = 256
    temperature: float = 0.3
    top_p: float = 0.9
    timeout: float = 180.0
    api_key: str = ""
    openai_model: str = ""


@dataclass(frozen=True)
class ModelGenerationResult:
    text: str
    model: str
    provider: str
    used_prompt: str
    latency_ms: int
    finish_reason: str | None = None
    raw: dict[str, Any] | None = None


def sanitize_text_for_device(text: str) -> str:
    return re.sub(r"^\s*<think>.*?</think>\s*", "", text, flags=re.DOTALL).strip()


class ModelProvider:
    provider_id: str = "provider"
    kind: str = "base"
    model: str = ""
    base_url: str = ""

    def __init__(self, provider_id: str, kind: str, model: str = "", base_url: str = "") -> None:
        self.provider_id = provider_id
        self.kind = kind
        self.model = model
        self.base_url = base_url

    def health(self) -> dict[str, Any]:
        raise NotImplementedError("health() not implemented")

    def generate(self, request: ModelGenerationRequest) -> ModelGenerationResult:
        raise NotImplementedError("generate() not implemented")

    def stream_generate(self, request: ModelGenerationRequest):  # pragma: no cover - capability stub.
        raise NotImplementedError("stream_generate() not implemented")

    @staticmethod
    def _measure_ms(start: float, end: float) -> int:
        return int((end - start) * 1000)

    @staticmethod
    def _ensure_text(payload: dict[str, Any], *, key: str = "text") -> str:
        content = payload.get(key, "")
        if not isinstance(content, str):
            raise AppError("MODEL_BAD_RESPONSE", "模型返回 text 非文本")
        return sanitize_text_for_device(content)

    @staticmethod
    def _now_ms() -> float:
        return time.time()
