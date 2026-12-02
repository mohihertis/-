#!/usr/bin/env python3
"""Pure deterministic rule policy for companion behavior."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Tuple

from .state import (
    ACTIVE_BEHAVIORS,
    COMPANION_MODES,
    VALID_BEHAVIORS,
    CompanionAction,
    CompanionState,
)

CompanionMode = Literal["quiet", "companion", "focus", "demo", "sleep"]
CompanionEventType = str
CompanionSource = str


DEFAULT_COOLDOWNS = {
    "active_behavior_cooldown_seconds": 1800,
    "greeting_cooldown_seconds": 43200,
    "celebration_cooldown_seconds": 60,
    "focus_mode_cooldown_seconds": 12,
}

FIXED_PHRASES = {
    "greet_once": "你回来了。",
    "task_completed": "这次完成了。",
    "focus_started": "今天继续吗？",
}

ALLOW_SPEECH_BEHAVIORS = {"greet_once", "task_completed"}

SUPPRESSION_DETAILS = {
    "cooldown": "该行为在冷却时间内，已抑制",
    "quiet_mode": "静默模式下抑制部分行为",
    "focus_mode": "专注模式下抑制该行为",
    "sleep_mode": "睡眠模式下抑制该行为",
    "already_greeted": "今日问候已触发，避免重复播报",
    "duplicate_event": "重复事件，避免重复执行",
    "invalid_event": "事件类型不受支持",
    "device_unavailable": "设备不可用，暂不下发表达",
    "lower_priority": "当前行为优先级不足",
    "no_action_needed": "当前事件无需下发动作",
}

MODE_DEFAULTS = {
    "quiet": {
        "speak": False,
        "low_entropy": True,
        "allow_active": True,
        "allow_cooldown": False,
    },
    "companion": {
        "speak": True,
        "low_entropy": False,
        "allow_active": True,
        "allow_cooldown": True,
    },
    "focus": {
        "speak": False,
        "low_entropy": True,
        "allow_active": False,
        "allow_cooldown": True,
    },
    "demo": {
        "speak": True,
        "low_entropy": False,
        "allow_active": True,
        "allow_cooldown": False,
    },
    "sleep": {
        "speak": False,
        "low_entropy": True,
        "allow_active": False,
        "allow_cooldown": False,
    },
}


@dataclass
class EventPolicyDecision:
    behavior: str
    suppress: bool = False
    reason: str | None = None
    reason_detail: str | None = None
    system_state: str | None = None
    expression: str | None = None
    animation: str | None = None
    speech: str | None = None
    priority: int = 30
    auto_revert_to_idle: bool = False
    extra_state: dict[str, object] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.extra_state is None:
            self.extra_state = {}


def clamp_mode(mode: str) -> str:
    normalized = str(mode or "").strip().lower()
    return normalized if normalized in COMPANION_MODES else "companion"


def clamp_event(event_type: str) -> str:
    normalized = str(event_type or "").strip().lower()
    return normalized


def _mode_allow_action(mode: str, behavior: str, allow_speech: bool) -> tuple[bool, str | None]:
    if mode == "sleep":
        if behavior in {"wake_up", "return_idle"}:
            return True, None
        return False, "sleep_mode"
    if mode == "quiet":
        if behavior == "greet_once" and not allow_speech:
            return True, "quiet_mode"
        if behavior in {"wake_up", "no_action", "return_idle", "go_to_sleep"}:
            return True, None
        return True, "quiet_mode"
    if mode == "focus":
        if behavior in {"look_at_user", "wake_up", "no_action", "return_idle", "go_to_sleep"}:
            return True, None
        return False, "focus_mode"
    return True, None


def apply_policy(
    state: CompanionState,
    event_type: CompanionEventType,
    source: CompanionSource,
    now_iso: str,
    now_ts: float,
    payload: dict,
    enable_fixed_phrase: bool = True,
) -> EventPolicyDecision:
    """
    Build one deterministic behavior decision from current state and event.

    No external I/O and no model calls are performed in this function.
    """
    event_type = clamp_event(event_type)
    mode = clamp_mode(state.mode)
    decision = EventPolicyDecision("no_action")
    if event_type not in (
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
    ):
        decision.behavior = "no_action"
        decision.suppress = False
        decision.reason_detail = "unsupported event"
        return decision

    if event_type == "user_present":
        if mode == "sleep":
            decision.behavior = "wake_up"
            decision.system_state = "idle"
            decision.expression = "happy"
            decision.animation = "wake_up"
            decision.speech = FIXED_PHRASES["greet_once"] if enable_fixed_phrase else None
            decision.extra_state["user_present"] = True
            decision.priority = 45
            return decision

        if mode in {"focus", "quiet"}:
            decision.behavior = "look_at_user"
            decision.system_state = "idle"
            decision.expression = "curious"
            decision.speech = None
            decision.extra_state["user_present"] = True
            return decision

        # companion / demo
        state.today_greeted = bool(state.today_greeted)
        if not state.today_greeted and mode in {"companion", "demo"}:
            decision.behavior = "greet_once"
            decision.system_state = "idle"
            decision.expression = "happy"
            decision.animation = "wake_up" if mode == "companion" else ""
            decision.speech = FIXED_PHRASES["greet_once"] if enable_fixed_phrase else None
            decision.extra_state["today_greeted"] = True
            decision.priority = 40
            return decision

        decision.behavior = "look_at_user"
        decision.system_state = "idle"
        decision.expression = "curious"
        decision.speech = None
        decision.extra_state["user_present"] = True
        return decision

    if event_type == "user_absent":
        decision.behavior = "no_action"
        decision.extra_state["user_present"] = False
        decision.extra_state["last_absent_at"] = now_iso
        return decision

    if event_type == "user_near":
        decision.behavior = "curious"
        decision.system_state = "idle"
        decision.expression = "curious"
        decision.speech = None
        if mode == "focus":
            decision.suppress = True
            decision.reason = "focus_mode"
            return decision
        return decision

    if event_type == "user_active":
        decision.behavior = "no_action"
        decision.system_state = state.system_state
        decision.expression = state.expression
        decision.extra_state["user_present"] = True
        decision.extra_state["update_energy"] = +0.03
        decision.extra_state["update_curiosity"] = +0.02
        return decision

    if event_type == "user_ignored":
        decision.behavior = "no_action"
        decision.system_state = state.system_state
        decision.extra_state["increment_ignored"] = 1
        return decision

    if event_type == "task_completed":
        decision.behavior = "celebrate"
        decision.system_state = "idle"
        decision.expression = "happy"
        decision.animation = "happy"
        decision.speech = FIXED_PHRASES["task_completed"] if enable_fixed_phrase else None
        decision.priority = 20
        return decision

    if event_type == "focus_started":
        decision.behavior = "focused"
        decision.system_state = "idle"
        decision.expression = "focused"
        decision.speech = None
        return decision

    if event_type == "focus_ended":
        decision.behavior = "return_idle"
        decision.system_state = "idle"
        decision.expression = "neutral"
        decision.speech = None
        return decision

    if event_type == "turn_started":
        decision.behavior = "no_action"
        if state.system_state == "sleeping":
            decision.behavior = "wake_up"
            decision.system_state = "idle"
            decision.expression = "neutral"
            decision.animation = "wake_up"
            return decision
        decision.system_state = "thinking"
        decision.expression = "focused"
        decision.speech = None
        decision.priority = 55
        return decision

    if event_type == "turn_completed":
        decision.behavior = "return_idle"
        decision.system_state = "idle"
        decision.expression = "neutral"
        decision.speech = None
        decision.auto_revert_to_idle = False
        decision.priority = 50
        return decision

    if event_type == "turn_failed":
        decision.behavior = "confused"
        decision.system_state = "error"
        decision.expression = "confused"
        decision.animation = "confused"
        decision.speech = None
        decision.priority = 60
        return decision

    if event_type == "turn_cancelled":
        decision.behavior = "return_idle"
        decision.system_state = "idle"
        decision.expression = "neutral"
        decision.speech = None
        decision.priority = 40
        return decision

    if event_type == "sleep_requested":
        decision.behavior = "go_to_sleep"
        decision.system_state = "sleeping"
        decision.expression = "sleepy"
        decision.animation = ""
        decision.speech = None
        return decision

    if event_type == "wake_requested":
        decision.behavior = "wake_up"
        decision.system_state = "idle"
        decision.expression = "happy"
        decision.animation = "wake_up"
        decision.speech = None
        return decision

    return decision


def allow_manual_action(action: str) -> bool:
    return str(action or "").strip().lower() in VALID_BEHAVIORS and action != "no_action"
