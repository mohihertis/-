#!/usr/bin/env python3
"""Centralized configuration helpers for the K230 Agent Console.

This module only reads environment variables and exposes typed defaults.
It intentionally contains no transport/model business logic and has no side effects
besides caching resolved values.
"""

from __future__ import annotations

from dataclasses import dataclass
from os import environ
from typing import Mapping, Optional

DEFAULT_GPU2_LLM_URL = ""
OPENAI_URL_SCHEME = "openai://"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = ""
DEFAULT_GPU2_SSH_HOST = ""
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
DEFAULT_MAX_BODY_BYTES = 64 * 1024
DEFAULT_MAX_SERIAL_LINE_BYTES = 12 * 1024


def _strip_env(value: Optional[str], fallback: str) -> str:
    return (value or fallback).strip()


def get_env(mapping: Mapping[str, str], name: str, fallback: str = "") -> str:
    """Read env-like mapping with deterministic fallback."""
    return _strip_env(mapping.get(name, ""), fallback)


def get_env_int(mapping: Mapping[str, str], name: str, fallback: int) -> int:
    raw = mapping.get(name, "")
    try:
        return int((raw or "").strip())
    except (TypeError, ValueError):
        return fallback


@dataclass(frozen=True)
class AppConfig:
    """Typed snapshot of current supported configuration."""

    llm_base_url: str = DEFAULT_GPU2_LLM_URL
    gpu2_ssh_host: str = DEFAULT_GPU2_SSH_HOST
    openai_api_key: str = ""
    openai_fallback_api_key: str = ""
    openai_base_url: str = DEFAULT_OPENAI_BASE_URL
    openai_default_model: str = DEFAULT_OPENAI_MODEL
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    max_serial_line_bytes: int = DEFAULT_MAX_SERIAL_LINE_BYTES

    @property
    def effective_openai_api_key(self) -> str:
        """Backward-compatible key selection priority:

        1) explicit openai_api_key
        2) K230_OPENAI_API_KEY
        3) OPENAI_API_KEY
        """
        if self.openai_api_key:
            return self.openai_api_key
        if self.openai_fallback_api_key:
            return self.openai_fallback_api_key
        return ""

    @classmethod
    def load(cls, env: Optional[Mapping[str, str]] = None) -> "AppConfig":
        source = environ if env is None else env
        return cls(
            llm_base_url=_strip_env(source.get("K230_LLM_BASE_URL"), DEFAULT_GPU2_LLM_URL),
            gpu2_ssh_host=_strip_env(source.get("K230_GPU2_SSH_HOST"), DEFAULT_GPU2_SSH_HOST),
            openai_api_key="",
            openai_fallback_api_key=_strip_env(
                source.get("K230_OPENAI_API_KEY") or source.get("OPENAI_API_KEY"),
                "",
            ),
            openai_base_url=_strip_env(source.get("K230_OPENAI_BASE_URL"), DEFAULT_OPENAI_BASE_URL).rstrip("/"),
            openai_default_model=_strip_env(source.get("K230_OPENAI_MODEL"), DEFAULT_OPENAI_MODEL),
            host=_strip_env(source.get("K230_AGENT_HOST"), DEFAULT_HOST),
            port=get_env_int(source, "K230_AGENT_PORT", DEFAULT_PORT),
            max_body_bytes=get_env_int(source, "K230_MAX_BODY_BYTES", DEFAULT_MAX_BODY_BYTES),
            max_serial_line_bytes=get_env_int(
                source,
                "K230_MAX_SERIAL_LINE_BYTES",
                DEFAULT_MAX_SERIAL_LINE_BYTES,
            ),
        )

    @property
    def has_openai_api_key(self) -> bool:
        return bool(self.effective_openai_api_key)


__all__ = [
    "DEFAULT_GPU2_LLM_URL",
    "OPENAI_URL_SCHEME",
    "DEFAULT_OPENAI_BASE_URL",
    "DEFAULT_OPENAI_MODEL",
    "DEFAULT_GPU2_SSH_HOST",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DEFAULT_MAX_BODY_BYTES",
    "DEFAULT_MAX_SERIAL_LINE_BYTES",
    "AppConfig",
    "get_env",
    "get_env_int",
]
