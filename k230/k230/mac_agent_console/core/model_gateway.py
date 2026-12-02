#!/usr/bin/env python3
"""Model gateway that selects providers and keeps call-site stable."""

from __future__ import annotations

import time
from dataclasses import replace
from dataclasses import dataclass
from typing import Optional

from ..config import DEFAULT_GPU2_LLM_URL
from ..config import DEFAULT_OPENAI_BASE_URL
from ..config import DEFAULT_OPENAI_MODEL
from ..config import OPENAI_URL_SCHEME
from ..errors import AppError
from ..providers.base import ModelGenerationRequest, ModelGenerationResult
from ..providers.gpu2_provider import GPU2Provider
from ..providers.openai_provider import OpenAICompatProvider, parse_openai_spec


@dataclass(frozen=True)
class ProviderContext:
    server_url: str
    openai_model: str | None
    openai_api_key: str | None


class ModelGateway:
    def resolve_provider_by_id(
        self,
        provider_id: str,
        *,
        model_name: str | None = None,
        api_key: str | None = None,
    ):
        normalized = (provider_id or "").strip().lower()
        if normalized == "gpu2-default":
            return GPU2Provider()
        if normalized == "openai-default":
            return OpenAICompatProvider(
                base_url=DEFAULT_OPENAI_BASE_URL,
                model=(model_name or DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL,
                api_key=api_key or "",
            )
        raise AppError("INVALID_REQUEST", f"不支持的 provider_id：{provider_id}")

    def resolve_provider(self, server_url: str, model_name: str | None = None, api_key: str | None = None):
        if server_url == DEFAULT_GPU2_LLM_URL:
            return GPU2Provider()

        if server_url.startswith(OPENAI_URL_SCHEME):
            base_url, default_model = parse_openai_spec(server_url)
            # Keep URL-defined model as default; caller may override per request.
            return OpenAICompatProvider(base_url=base_url, model=default_model, api_key=api_key or "")

        # 兼容原有直连 HTTP 场景
        raise AppError("INVALID_REQUEST", f"不支持的服务地址：{server_url}")

    def health(self, server_url: str, *, openai_model: str | None = None, openai_api_key: str | None = None):
        provider = self.resolve_provider(server_url, model_name=openai_model, api_key=openai_api_key)
        started = time.time()
        result = provider.health()
        latency = int((time.time() - started) * 1000)
        result["latency_ms"] = latency
        result.setdefault("provider", provider.kind)
        return result

    def generate(self, server_url: str, payload: ModelGenerationRequest, *, request_model: str | None = None) -> ModelGenerationResult:
        provider = self.resolve_provider(server_url, model_name=request_model, api_key=payload.api_key)
        request = payload
        if request_model:
            request = replace(payload, openai_model=request_model)
        return provider.generate(request)

    def list_providers(self):
        return [
            {"id": "gpu2-default", "kind": "gpu2", "display_name": "GPU2", "base_url": DEFAULT_GPU2_LLM_URL, "model": ""},
            {"id": "openai-default", "kind": "openai_compatible", "display_name": "OpenAI Compatible", "base_url": "https://api.openai.com/v1", "model": ""},
        ]
