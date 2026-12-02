#!/usr/bin/env python3
"""Shared application error model for K230 Agent Console."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class AppError(Exception):
    """Structured error used by API and internal orchestration paths."""

    code: str
    message: str
    retryable: bool = False
    details: Mapping[str, Any] | None = field(default_factory=dict)
    status_code: int = 500

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": bool(self.retryable),
                "details": dict(self.details or {}),
            },
        }

    def with_details(self, **updates: Any) -> "AppError":
        merged = dict(self.details or {})
        merged.update(updates)
        return AppError(
            code=self.code,
            message=self.message,
            retryable=self.retryable,
            details=merged,
            status_code=self.status_code,
        )

    def __str__(self) -> str:  # pragma: no cover - formatting helper.
        prefix = f"{self.code}: " if self.code else ""
        return f"{prefix}{self.message}"


def error_code(error: BaseException) -> str:
    return error.__class__.__name__


def is_retryable(error: BaseException) -> bool:
    if isinstance(error, AppError):
        return bool(error.retryable)
    return False

