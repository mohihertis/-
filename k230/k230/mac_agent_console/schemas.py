#!/usr/bin/env python3
"""Simple request/response schema helpers used by the local controller.

No third-party validation dependency is introduced by design.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from .errors import AppError


SENSITIVE_KEYS = {
    "api_key",
    "openai_api_key",
    "authorization",
    "x_api_key",
    "token",
    "secret",
}


def dump_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)


def parse_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError("INVALID_REQUEST", f"请求正文 JSON 解析失败: {exc}") from exc


def ensure_mapping(payload: Any, field_name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise AppError("INVALID_REQUEST", f"{field_name} 必须是对象")
    return payload


def ensure_str(
    payload: Mapping[str, Any],
    key: str,
    *,
    required: bool = False,
    default: Optional[str] = None,
    trim: bool = True,
) -> str | None:
    if key not in payload:
        if required:
            raise AppError("INVALID_REQUEST", f"{key} 缺失")
        return default

    value = payload[key]
    if value is None:
        if required:
            raise AppError("INVALID_REQUEST", f"{key} 不能为空")
        return default

    if not isinstance(value, str):
        raise AppError("INVALID_REQUEST", f"{key} 必须是字符串")
    text = value.strip() if trim else value
    if required and not text:
        raise AppError("INVALID_REQUEST", f"{key} 不能为空")
    return text


def ensure_int(
    payload: Mapping[str, Any],
    key: str,
    *,
    required: bool = False,
    default: Optional[int] = None,
    min_value: Optional[int] = None,
    max_value: Optional[int] = None,
) -> int | None:
    if key not in payload:
        if required:
            raise AppError("INVALID_REQUEST", f"{key} 缺失")
        return default

    value = payload[key]
    if value is None:
        if required:
            raise AppError("INVALID_REQUEST", f"{key} 不能为空")
        return default

    try:
        number = int(value)
    except (TypeError, ValueError):
        raise AppError("INVALID_REQUEST", f"{key} 必须是整数")

    if min_value is not None and number < min_value:
        raise AppError("INVALID_REQUEST", f"{key} 小于最小值 {min_value}")
    if max_value is not None and number > max_value:
        raise AppError("INVALID_REQUEST", f"{key} 大于最大值 {max_value}")
    return number


def sanitize_value(value: Any, *, keep_prefix: int = 4, keep_suffix: int = 3) -> str:
    text = "" if value is None else str(value)
    if len(text) <= keep_prefix + keep_suffix:
        return "*" * min(len(text), 8)
    return f"{text[:keep_prefix]}***{text[-keep_suffix:]}"


def redact_sensitive(obj: Any) -> Any:
    if isinstance(obj, dict):
        redacted = {}
        for key, value in obj.items():
            if str(key).lower() in SENSITIVE_KEYS:
                redacted[key] = sanitize_value(value)
            else:
                redacted[key] = redact_sensitive(value)
        return redacted
    if isinstance(obj, (list, tuple)):
        return [redact_sensitive(item) for item in obj]
    return obj


@dataclass(frozen=True)
class HealthPayload:
    server_url: str
    openai_api_key: Optional[str] = None
    openai_model: Optional[str] = None


def parse_health_payload(payload: Mapping[str, Any]) -> HealthPayload:
    ensure_mapping(payload)
    server_url = ensure_str(payload, "server_url", required=True)
    api_key = ensure_str(payload, "openai_api_key", default=None)
    model = ensure_str(payload, "openai_model", default=None)
    return HealthPayload(server_url=server_url, openai_api_key=api_key, openai_model=model)


@dataclass(frozen=True)
class SerialPayload:
    serial_port: str
    baudrate: int = 115200


def parse_serial_payload(payload: Mapping[str, Any]) -> SerialPayload:
    ensure_mapping(payload)
    serial_port = ensure_str(payload, "serial_port", required=True)
    baudrate = ensure_int(payload, "baudrate", default=115200, min_value=9600, max_value=921600)
    return SerialPayload(serial_port=serial_port, baudrate=baudrate)


@dataclass(frozen=True)
class GeneratePayload:
    server_url: str
    prompt: str
    serial_port: str = ""
    baudrate: int = 115200
    max_new_tokens: int = 256
    openai_api_key: Optional[str] = None
    openai_model: Optional[str] = None


def parse_generate_payload(payload: Mapping[str, Any]) -> GeneratePayload:
    ensure_mapping(payload)
    server_url = ensure_str(payload, "server_url", required=True)
    prompt = ensure_str(payload, "prompt", required=True)
    serial_port = ensure_str(payload, "serial_port", required=False, default="") or ""
    baudrate = ensure_int(payload, "baudrate", default=115200, min_value=9600, max_value=921600)
    max_tokens = ensure_int(payload, "max_new_tokens", default=256, min_value=1, max_value=1024)
    api_key = ensure_str(payload, "openai_api_key", default=None)
    model = ensure_str(payload, "openai_model", default=None)
    return GeneratePayload(
        server_url=server_url,
        prompt=prompt,
        serial_port=serial_port,
        baudrate=baudrate or 115200,
        max_new_tokens=max_tokens or 256,
        openai_api_key=api_key,
        openai_model=model,
    )


__all__ = [
    "SENSITIVE_KEYS",
    "dump_json",
    "parse_json",
    "ensure_mapping",
    "ensure_str",
    "ensure_int",
    "sanitize_value",
    "redact_sensitive",
    "HealthPayload",
    "SerialPayload",
    "GeneratePayload",
    "parse_health_payload",
    "parse_serial_payload",
    "parse_generate_payload",
]
