#!/usr/bin/env python3
"""OpenAI-compatible provider."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib import error, parse, request

from ..config import DEFAULT_OPENAI_BASE_URL, DEFAULT_OPENAI_MODEL, OPENAI_URL_SCHEME
from ..errors import AppError
from .base import ModelGenerationRequest, ModelGenerationResult, ModelProvider


def parse_openai_spec(base_url: str) -> tuple[str, str]:
    if not base_url.startswith(OPENAI_URL_SCHEME):
        raise AppError("INVALID_REQUEST", "OpenAI 地址必须以 openai:// 开头")

    spec = base_url[len(OPENAI_URL_SCHEME):].strip()
    if not spec:
        return DEFAULT_OPENAI_BASE_URL, DEFAULT_OPENAI_MODEL

    candidate = spec if "://" in spec else f"https://{spec}"
    parsed = parse.urlparse(candidate)
    if not parsed.scheme.startswith("http"):
        raise AppError("INVALID_REQUEST", "OpenAI 地址必须是 http / https")

    query = parse.parse_qs(parsed.query)
    model = query.get("model", [DEFAULT_OPENAI_MODEL])[0].strip() or DEFAULT_OPENAI_MODEL

    path = parsed.path or ""
    if path.endswith("/chat/completions"):
        path = path[: -len("/chat/completions")]
    elif path.endswith("/models"):
        path = path[: -len("/models")]
    path = path.rstrip("/")
    if not path:
        path = "/v1"
    normalized_base = parse.urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))
    return normalized_base, model


def build_headers(api_key: str) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
        "X-API-Key": api_key,
        "Content-Type": "application/json",
    }


@dataclass
class OpenAICompatConfig:
    base_url: str
    model: str
    api_key: str


class OpenAICompatProvider(ModelProvider):
    def __init__(self, base_url: str, model: str, api_key: str) -> None:
        super().__init__(provider_id="openai-default", kind="openai_compatible", model=model, base_url=base_url)
        if not api_key:
            raise AppError("MODEL_AUTH_FAILED", "未配置 OpenAI API Key，请设置 K230_OPENAI_API_KEY 或在页面填写 API Key")
        self.config = OpenAICompatConfig(base_url=base_url, model=model, api_key=api_key)

    def health(self) -> dict:
        req = request.Request(
            self.config.base_url.rstrip("/") + "/models",
            headers=build_headers(self.config.api_key),
            method="GET",
        )
        try:
            with request.urlopen(req, timeout=15.0) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except error.HTTPError as exc:
            detail = self._read_error(exc)
            if exc.code == 401:
                raise AppError("MODEL_AUTH_FAILED", f"OpenAI鉴权失败: {detail}", retryable=False)
            raise AppError("MODEL_UNAVAILABLE", f"模型服务不可用: {detail}", retryable=True)
        except Exception as exc:
            raise AppError("MODEL_TIMEOUT" if isinstance(exc, TimeoutError) else "MODEL_UNAVAILABLE", str(exc))

        models = payload.get("data", [])
        model_loaded = True
        if isinstance(models, list) and models:
            model_loaded = any(
                (isinstance(item, dict) and (
                    str(item.get("id", "")) == self.config.model
                    or str(item.get("model", "")) == self.config.model
                    or str(item.get("name", "")) == self.config.model
                ))
                for item in models
            )

        return {
            "status": "ok",
            "model_loaded": model_loaded,
            "model": self.config.model,
            "provider": "OpenAI v1",
            "raw": payload,
        }

    def generate(self, request_ctx: ModelGenerationRequest) -> ModelGenerationResult:
        model = request_ctx.openai_model or self.config.model
        payload = {
            "model": self.config.model if not model else model,
            "messages": [{"role": "user", "content": request_ctx.prompt}],
            "max_tokens": request_ctx.max_new_tokens,
            "temperature": request_ctx.temperature,
            "top_p": request_ctx.top_p,
            "stream": False,
        }
        req = request.Request(
            self.config.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=build_headers(self.config.api_key),
            method="POST",
        )
        started = self._now_ms()
        try:
            with request.urlopen(req, timeout=request_ctx.timeout) as response:
                raw = json.loads(response.read().decode("utf-8", errors="replace"))
        except error.HTTPError as exc:
            detail = self._read_error(exc)
            if exc.code == 401:
                raise AppError("MODEL_AUTH_FAILED", f"OpenAI鉴权失败: {detail}", retryable=False, details={"status_code": exc.code})
            raise AppError("MODEL_UNAVAILABLE", f"模型服务不可用: {detail}", retryable=True, details={"status_code": exc.code})
        except TimeoutError as exc:
            raise AppError("MODEL_TIMEOUT", "模型调用超时", retryable=True) from exc
        except json.JSONDecodeError as exc:
            raise AppError("MODEL_BAD_RESPONSE", "OpenAI 返回非 JSON") from exc
        except Exception as exc:
            raise AppError("MODEL_UNAVAILABLE", str(exc), retryable=True) from exc

        choices = raw.get("choices") if isinstance(raw, dict) else None
        if not isinstance(choices, list):
            raise AppError("MODEL_BAD_RESPONSE", "OpenAI 响应缺少 choices")
        answer = ""
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message", {})
            if not isinstance(message, dict):
                continue
            content = message.get("content", "")
            if isinstance(content, str) and content.strip():
                answer = content
                break

        if not isinstance(raw, dict):
            raise AppError("MODEL_BAD_RESPONSE", "OpenAI 响应结构错误")
        if not answer:
            raise AppError("MODEL_BAD_RESPONSE", "OpenAI 响应缺少可用文本")

        latency = self._measure_ms(started, self._now_ms())
        return ModelGenerationResult(
            text=self._ensure_text({"text": answer}, key="text"),
            model=str(raw.get("model", self.config.model) or self.config.model),
            provider=self.kind,
            used_prompt=request_ctx.prompt,
            latency_ms=latency,
            finish_reason=str((
                choices[0].get("finish_reason")
                if isinstance(choices, list) and choices else "stop"
            )),
            raw=raw,
        )

    @staticmethod
    def _read_error(exc: error.HTTPError) -> str:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return str(parsed.get("message", parsed.get("error") or raw))
        except json.JSONDecodeError:
            pass
        return raw or str(exc)
