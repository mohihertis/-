#!/usr/bin/env python3
"""State and data models for the minimal Companion Engine.

The engine keeps all companion data in memory and does not persist it to disk.
"""

from __future__ import annotations

import copy
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

COMPANION_MODES = {"quiet", "companion", "focus", "demo", "sleep"}
VALID_SOURCES = {
    "web_debug",
    "system",
    "turn",
    "test",
    "camera",
    "button",
}
VALID_EVENTS = {
    "user_present",
    "user_absent",
    "user_near",
    "user_active",
    "user_ignored",
    "task_completed",
    "focus_started",
    "focus_ended",
    "turn_started",
    "turn_completed",
    "turn_failed",
    "turn_cancelled",
    "sleep_requested",
    "wake_requested",
}
VALID_BEHAVIORS = {
    "wake_up",
    "look_at_user",
    "greet_once",
    "curious",
    "focused",
    "celebrate",
    "confused",
    "become_sleepy",
    "go_to_sleep",
    "return_idle",
    "no_action",
}

SUPPRESSION_REASONS = {
    "cooldown",
    "quiet_mode",
    "focus_mode",
    "sleep_mode",
    "already_greeted",
    "duplicate_event",
    "invalid_event",
    "device_unavailable",
    "lower_priority",
    "no_action_needed",
}

ACTIVE_BEHAVIORS = {
    "wake_up",
    "look_at_user",
    "greet_once",
    "curious",
    "focused",
    "celebrate",
    "confused",
    "become_sleepy",
    "go_to_sleep",
}

SYSTEM_STATES = ("offline", "idle", "listening", "thinking", "speaking", "error", "sleeping", "focused")
EXPRESSIONS = ("neutral", "curious", "happy", "focused", "confused", "sleepy")
ANIMATIONS = ("", "wake_up", "happy", "confused", "error")

DEFAULT_COMPANION_CONFIG = {
    "device_id": "k230-default",
    "mode": "companion",
    "energy": 0.70,
    "curiosity": 0.30,
    "familiarity": 0.20,
    "ignored_active_count": 0,
    "today_greeted": False,
    "active_behavior_cooldown_seconds": 1800,
}


def _clip_0_1(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return round(float(value), 3)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _normalize_event_timestamp(raw: str | None) -> str:
    if not raw:
        return _now_iso()
    if not isinstance(raw, str):
        return _now_iso()
    raw = raw.strip()
    if not raw:
        return _now_iso()
    return raw


@dataclass
class CompanionState:
    """In-memory companion state."""

    device_id: str = DEFAULT_COMPANION_CONFIG["device_id"]
    mode: str = DEFAULT_COMPANION_CONFIG["mode"]
    system_state: str = "idle"
    expression: str = "neutral"
    user_present: bool = False
    energy: float = DEFAULT_COMPANION_CONFIG["energy"]
    curiosity: float = DEFAULT_COMPANION_CONFIG["curiosity"]
    familiarity: float = DEFAULT_COMPANION_CONFIG["familiarity"]
    today_greeted: bool = DEFAULT_COMPANION_CONFIG["today_greeted"]
    ignored_active_count: int = DEFAULT_COMPANION_CONFIG["ignored_active_count"]
    last_event_at: Optional[str] = None
    last_interaction_at: Optional[str] = None
    last_greeting_at: Optional[str] = None
    last_celebration_at: Optional[str] = None
    last_active_behavior_at: Optional[str] = None
    active_behavior_cooldown_seconds: float = DEFAULT_COMPANION_CONFIG["active_behavior_cooldown_seconds"]
    sleep_started_at: Optional[str] = None
    updated_at: str = field(default_factory=_now_iso)
    temporary_state: bool = True
    _last_action_id: str = ""
    _last_event_id: str = ""
    _suppressed_last_reason: str = ""
    _cooldown_override_seconds: float = 0.0

    def normalized(self) -> "CompanionState":
        state = copy.deepcopy(self)
        state.mode = state.mode if state.mode in COMPANION_MODES else "companion"
        state.system_state = state.system_state if state.system_state in SYSTEM_STATES else "idle"
        state.expression = state.expression if state.expression in EXPRESSIONS else "neutral"
        state.energy = _clip_0_1(state.energy)
        state.curiosity = _clip_0_1(state.curiosity)
        state.familiarity = _clip_0_1(state.familiarity)
        if state.active_behavior_cooldown_seconds <= 0:
            state.active_behavior_cooldown_seconds = DEFAULT_COMPANION_CONFIG["active_behavior_cooldown_seconds"]
        if state.ignored_active_count < 0:
            state.ignored_active_count = 0
        return state

    def to_public_dict(self, now: Optional[float] = None) -> dict[str, Any]:
        state = self.normalized()
        now = _now_float() if now is None else float(now)
        return {
            "device_id": state.device_id,
            "mode": state.mode,
            "system_state": state.system_state,
            "expression": state.expression,
            "user_present": bool(state.user_present),
            "energy": state.energy,
            "curiosity": state.curiosity,
            "familiarity": state.familiarity,
            "today_greeted": bool(state.today_greeted),
            "ignored_active_count": int(state.ignored_active_count),
            "cooldown_remaining_seconds": state.compute_cooldown_remaining(now),
            "last_event": state.last_event_at,
            "last_action": None,
            "temporary_state": bool(state.temporary_state),
            "updated_at": state.updated_at,
        }

    def compute_cooldown_remaining(self, now: Optional[float] = None) -> float:
        if self.last_active_behavior_at is None:
            return 0.0
        try:
            last = _parse_timestamp(self.last_active_behavior_at)
        except ValueError:
            return 0.0
        now_value = _now_float() if now is None else float(now)
        expiry = last + self._effective_active_cooldown_seconds()
        remain = expiry - now_value
        return max(0.0, round(remain, 3))

    def _is_in_cooldown(self, last_ts: Optional[str], now: float, cooldown_seconds: float) -> bool:
        if cooldown_seconds <= 0:
            return False
        if not last_ts:
            return False
        try:
            last_ts_value = _parse_timestamp(last_ts)
        except ValueError:
            return False
        return (now - last_ts_value) < float(cooldown_seconds)

    def greeting_due(self, now_ts: float, cooldown_seconds: float) -> bool:
        return self._is_in_cooldown(self.last_greeting_at, now_ts, float(cooldown_seconds))

    def celebration_due(self, now_ts: float, cooldown_seconds: float) -> bool:
        return self._is_in_cooldown(self.last_celebration_at, now_ts, float(cooldown_seconds))

    def _effective_active_cooldown_seconds(self) -> float:
        if self._cooldown_override_seconds > 0:
            return self._cooldown_override_seconds
        multiplier = 1 + min(self.ignored_active_count, 3)
        base = float(self.active_behavior_cooldown_seconds or DEFAULT_COMPANION_CONFIG["active_behavior_cooldown_seconds"])
        return base * multiplier

    def set_last_active_time(self, now_iso: str, now_ts: float, cooldown_override_seconds: float | None = None) -> None:
        self.last_active_behavior_at = now_iso
        if cooldown_override_seconds is not None:
            self._cooldown_override_seconds = max(0.0, float(cooldown_override_seconds))
        self.updated_at = _now_iso()

    def mark_touched(self, event_id: Optional[str], now_iso: str) -> None:
        self.last_event_at = now_iso
        if event_id:
            self._last_event_id = event_id
        self.updated_at = _now_iso()


@dataclass
class CompanionAction:
    action_id: str
    event_id: str
    device_id: str
    behavior: str
    system_state: str = "idle"
    expression: str = "neutral"
    animation: str = ""
    subtitle: str = ""
    speech: str | None = None
    priority: int = 30
    executed: bool = False
    suppressed: bool = False
    suppression_reason: str | None = None
    suppression_detail: str | None = None
    created_at: str = field(default_factory=_now_iso)
    device_delivery: dict[str, Any] = field(default_factory=dict)
    duplicate: bool = False
    no_action: bool = False
    auto_revert_to_idle: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def empty(
        cls,
        event_id: str,
        device_id: str,
        suppression_reason: str | None = "no_action_needed",
        detail: str | None = None,
    ) -> "CompanionAction":
        return cls(
            action_id=f"action_{uuid.uuid4().hex[:12]}",
            event_id=event_id,
            device_id=device_id,
            behavior="no_action",
            system_state="idle",
            expression="neutral",
            animation="",
            subtitle="",
            speech=None,
            executed=False,
            suppressed=False,
            suppression_reason=suppression_reason,
            suppression_detail=detail,
            no_action=True,
        )


def _now_float() -> float:
    return float(time.time())


def _parse_timestamp(value: str) -> float:
    if not value:
        raise ValueError("empty")
    if value.endswith("Z"):
        from datetime import datetime, timezone

        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            ts = time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
            return time.mktime(ts)
    raise ValueError("unsupported")


def build_event_identity(event_type: str, event_id: str | None) -> str:
    if event_id:
        return f"{str(event_type)}:{str(event_id)}"
    return f"{str(event_type)}:{uuid.uuid4().hex[:12]}"
