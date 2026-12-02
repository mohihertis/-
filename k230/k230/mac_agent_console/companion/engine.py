#!/usr/bin/env python3
"""Companion Engine runtime for the Mac-side deterministic behavior layer."""

from __future__ import annotations

import copy
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .policy import (
    DEFAULT_COOLDOWNS,
    ALLOW_SPEECH_BEHAVIORS,
    SUPPRESSION_DETAILS,
    apply_policy,
)
from .policy import DEFAULT_COOLDOWNS as DEFAULT_COOLDOWN_CONFIG
from .state import (
    ACTIVE_BEHAVIORS,
    COMPANION_MODES,
    CompanionAction,
    CompanionState,
    VALID_BEHAVIORS,
    VALID_EVENTS,
    SUPPRESSION_REASONS,
    build_event_identity,
    _now_float,
)


def _iso_now(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts or _now_float()))


def _to_float_timestamp(value: Any, now: float) -> float:
    if not value:
        return now
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return now

    raw = value.strip()
    if not raw:
        return now

    from datetime import datetime
    try:
        candidate = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        ts = candidate.timestamp()
    except (ValueError, TypeError, OverflowError):
        try:
            ts = float(raw)
        except ValueError:
            return now
    if ts > now + 10:
        return now
    return ts


def _normalize_value(value: Any, default: str) -> str:
    text = str(value or "").strip()
    return text or default


@dataclass
class CompanionEngine:
    """Minimal in-memory deterministic behavior engine."""

    clock: Callable[[], float] = field(default_factory=lambda: _now_float)
    state: CompanionState = field(default_factory=CompanionState)
    event_results: dict[str, CompanionAction] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    mode_history: list[tuple[float, str]] = field(default_factory=list)
    greeting_cooldown_seconds: float = DEFAULT_COOLDOWN_CONFIG["greeting_cooldown_seconds"]
    celebration_cooldown_seconds: float = DEFAULT_COOLDOWN_CONFIG["celebration_cooldown_seconds"]
    focus_mode_cooldown_seconds: float = DEFAULT_COOLDOWN_CONFIG["focus_mode_cooldown_seconds"]

    def reset(self) -> CompanionState:
        with self.lock:
            self.state = CompanionState()
            self.state._last_action_id = ""
            self.state._last_event_id = ""
            self.state._suppressed_last_reason = ""
            self.state.updated_at = _iso_now(self.clock())
            self.event_results.clear()
            self.mode_history.append((self.clock(), self.state.mode))
            return self.snapshot()

    def set_mode(self, mode: str, event_meta: Optional[dict[str, Any]] = None) -> CompanionAction:
        mode = str(mode or "").strip().lower()
        if not mode:
            mode = self.state.mode
        if mode not in COMPANION_MODES:
            raise ValueError("Invalid companion mode")

        event_id = build_event_identity("mode_switch", event_meta.get("event_id") if event_meta else None) if event_meta else f"mode_{uuid.uuid4().hex[:12]}"
        payload = {"value": mode}
        return self.process_event(
            {
                "event_id": event_id,
                "device_id": self.state.device_id,
                "type": "wake_requested" if self.state.mode == "sleep" and mode != "sleep" else "sleep_requested" if mode == "sleep" and self.state.mode != "sleep" else "user_active",
                "source": "system",
                "payload": payload,
            }
        )

    def status(self) -> dict[str, Any]:
        with self.lock:
            snapshot = self.state.to_public_dict(self.clock())
            snapshot["last_action"] = getattr(self.state, "_last_action", None)
            snapshot["last_event"] = getattr(self.state, "_last_event", None)
            return snapshot

    def process_event(
        self,
        event: dict[str, Any],
        *,
        enable_fixed_phrase: bool = True,
    ) -> CompanionAction:
        with self.lock:
            now = self.clock()
            event_id = _normalize_value(event.get("event_id"), uuid.uuid4().hex[:12])
            event_type = _normalize_value(event.get("type"), "")
            source = _normalize_value(event.get("source"), "system")
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            device_id = _normalize_value(event.get("device_id"), self.state.device_id)
            event_ts = _to_float_timestamp(event.get("timestamp"), now)
            event_ts = max(event_ts, now - 86400)

            if event_type not in VALID_EVENTS:
                self.state._suppressed_last_reason = "invalid_event"
                self.state._last_event = {
                    "event_id": event_id,
                    "type": event_type,
                    "source": source,
                    "timestamp": _iso_now(event_ts),
                    "duplicate": False,
                    "suppressed": True,
                }
                action = CompanionAction.empty(
                    event_id,
                    device_id,
                    suppression_reason="invalid_event",
                    detail=SUPPRESSION_DETAILS.get("invalid_event"),
                )
                action.suppressed = True
                self.state._last_action = action.to_dict()
                self.state._last_event_id = event_id
                self.state._suppressed_last_reason = "invalid_event"
                return action

            if event_id in self.event_results:
                action = copy.deepcopy(self.event_results[event_id])
                action.duplicate = True
                action.suppression_reason = action.suppression_reason or "duplicate_event"
                action.suppression_detail = action.suppression_detail or "该事件已处理过"
                return action

            self.state.mark_touched(event_id, _iso_now(event_ts))
            now_ts = event_ts
            now_iso = _iso_now(now_ts)

            decision = apply_policy(
                self.state,
                event_type,
                source,
                now_iso,
                now_ts,
                payload or {},
                enable_fixed_phrase=enable_fixed_phrase,
            )
            action = self._build_action(
                event_id,
                device_id,
                event_type,
                source,
                decision,
                now_ts,
                now_iso,
                payload,
            )

            if action.suppression_reason not in SUPPRESSION_REASONS:
                action.suppression_reason = action.suppression_reason or None
            if action.suppression_detail is None and action.suppression_reason:
                action.suppression_detail = SUPPRESSION_DETAILS.get(
                    action.suppression_reason,
                    action.suppression_detail,
                )

            # keep last event/action for status/debug
            self.state._last_event = {
                "event_id": event_id,
                "type": event_type,
                "source": source,
                "timestamp": now_iso,
                "duplicate": False,
            }
            self.state._last_action = action.to_dict()
            self.state._last_event_id = event_id
            self.state._suppressed_last_reason = action.suppression_reason or ""

            if action.behavior in ACTIVE_BEHAVIORS and action.suppression_reason is None:
                self.state.set_last_active_time(now_iso, now_ts)

            self.event_results[event_id] = copy.deepcopy(action)
            self.state.updated_at = now_iso

            return copy.deepcopy(action)

    def apply_manual_action(
        self,
        behavior: str,
        device_id: Optional[str] = None,
        speech: str | None = None,
        now: Optional[float] = None,
        *,
        event_source: str = "system",
    ) -> CompanionAction:
        with self.lock:
            now = now if now is not None else self.clock()
            behavior = str(behavior or "").strip().lower()
            if behavior not in VALID_BEHAVIORS or behavior == "no_action":
                raise ValueError("Invalid companion action")
            if behavior == "no_action":
                return CompanionAction.empty(f"manual_{uuid.uuid4().hex[:12]}", device_id or self.state.device_id, suppression_reason="no_action_needed")

            now_iso = _iso_now(now)
            action = self._manual_action_to_action(
                f"manual_{uuid.uuid4().hex[:12]}",
                device_id or self.state.device_id,
                behavior,
                speech,
            )
            action.executed = False
            self.state._last_event = {
                "event_id": action.event_id,
                "type": f"manual.{behavior}",
                "source": event_source,
                "timestamp": now_iso,
                "duplicate": False,
            }
            self.state._last_event_id = action.event_id
            self.state._last_action = action.to_dict()
            self.event_results[action.event_id] = copy.deepcopy(action)
            self.state.updated_at = now_iso
            return action

    def _build_action(
        self,
        event_id: str,
        device_id: str,
        event_type: str,
        source: str,
        decision,
        now_ts: float,
        now_iso: str,
        payload: dict[str, Any],
    ) -> CompanionAction:
        behavior = str(decision.behavior or "no_action").strip().lower()
        if behavior not in VALID_BEHAVIORS:
            behavior = "no_action"

        action = CompanionAction(
            action_id=f"action_{uuid.uuid4().hex[:12]}",
            event_id=event_id,
            device_id=device_id,
            behavior=behavior,
            system_state=self.state.system_state,
            expression=self.state.expression,
            animation="",
            priority=decision.priority,
            suppression_reason=decision.reason,
            suppression_detail=decision.reason_detail,
        )

        # source-specific event side effects
        if source not in {"web_debug", "system", "turn", "test", "camera", "button"}:
            action.suppression_reason = "invalid_event"
            action.suppressed = True
            return action

        if decision.extra_state is None:
            decision.extra_state = {}

        for key, value in decision.extra_state.items():
            if key == "today_greeted":
                self.state.today_greeted = bool(value)
            elif key == "user_present":
                self.state.user_present = bool(value)
            elif key == "last_absent_at":
                self.state.sleep_started_at = str(value)
            elif key == "update_energy":
                self.state.energy = min(1.0, self.state.energy + float(value))
            elif key == "update_curiosity":
                self.state.curiosity = min(1.0, self.state.curiosity + float(value))
            elif key == "increment_ignored":
                self.state.ignored_active_count = int(self.state.ignored_active_count + int(value))
            elif key == "clear_ignored":
                self.state.ignored_active_count = 0
            elif key == "set_mode":
                next_mode = str(value or "companion").strip()
                if next_mode in COMPANION_MODES:
                    self.state.mode = next_mode

        # greeting suppression check
        if behavior == "greet_once" and self.state.today_greeted:
            action.suppression_reason = "already_greeted"
            action.suppressed = True
            self.state.updated_at = now_iso
            return action

        # first-mode action and cooldown checks
        action_behavior_allowed = True
        if decision.reason in ("cooldown", "focus_mode", "sleep_mode", "quiet_mode", "already_greeted", "no_action_needed", "duplicate_event"):
            action.suppressed = True
            action_behavior_allowed = False

        if behavior == "greet_once" and self.state.greeting_due(now_ts, self.greeting_cooldown_seconds):
            action.suppression_reason = action.suppression_reason or "cooldown"
            action.suppressed = True
            action_behavior_allowed = False
        if behavior == "celebrate" and self.state.celebration_due(now_ts, self.celebration_cooldown_seconds):
            action.suppression_reason = action.suppression_reason or "cooldown"
            action.suppressed = True
            action_behavior_allowed = False

        if not action_behavior_allowed and not action.suppressed:
            action.suppressed = True

        # mode guard
        if self.state.mode == "sleep" and behavior not in {"go_to_sleep", "wake_up"}:
            action.suppressed = True
            action.suppression_reason = action.suppression_reason or "sleep_mode"
        if self.state.mode == "focus" and behavior in {"greet_once", "curious", "celebrate"}:
            action.suppressed = True
            action.suppression_reason = action.suppression_reason or "focus_mode"
        if self.state.mode == "quiet" and behavior in {"greet_once", "celebrate"}:
            if behavior in ALLOW_SPEECH_BEHAVIORS:
                # keep behavior but strip speech
                decision.speech = None
            action.suppression_reason = action.suppression_reason or "quiet_mode"

        if action.suppressed:
            action.executed = False
            self.state.updated_at = now_iso
            if behavior != "no_action":
                action.system_state = self.state.system_state
                action.expression = self.state.expression
                action.animation = ""
            return action

        if action.behavior == "no_action":
            action.executed = False
            action.suppression_reason = action.suppression_reason or "no_action_needed"
            action.suppressed = False
            if decision.system_state:
                action.system_state = decision.system_state
                self.state.system_state = decision.system_state
            if decision.expression:
                action.expression = decision.expression
                self.state.expression = decision.expression
            if decision.auto_revert_to_idle:
                self.state.system_state = decision.system_state or self.state.system_state
            self.state.updated_at = now_iso
            if action.suppression_reason not in SUPPRESSION_REASONS:
                action.suppression_reason = None
            action.suppression_detail = action.suppression_detail or (
                SUPPRESSION_DETAILS.get(action.suppression_reason) if action.suppression_reason else None
            )
            return action

        action.executed = False
        action.suppressed = False
        action.suppression_reason = None

        state, visual = self._resolve_action_behavior(behavior, payload, decision.speech)

        action.system_state = state.get("system_state", action.system_state)
        action.expression = state.get("expression", action.expression)
        action.animation = state.get("animation", "")
        action.subtitle = state.get("subtitle", "")
        action.speech = state.get("speech")
        action.auto_revert_to_idle = state.get("auto_revert_to_idle", False)
        action.priority = max(1, decision.priority)

        if event_type in {"wake_requested", "wake_up"}:
            self.state.mode = "companion"
            self.state.sleep_started_at = None
            action.expression = "happy"

        if behavior in {"wake_up", "go_to_sleep"}:
            if behavior == "go_to_sleep":
                self.state.mode = "sleep"
                self.state.sleep_started_at = now_iso
            if behavior == "wake_up":
                self.state.mode = "companion"

        # sync base state
        self.state.system_state = action.system_state
        self.state.expression = action.expression
        if behavior == "greet_once":
            self.state.last_greeting_at = now_iso
        if behavior == "celebrate":
            self.state.last_celebration_at = now_iso
        self.state.updated_at = now_iso
        return action

    def _resolve_action_behavior(
        self,
        behavior: str,
        payload: dict[str, Any],
        default_speech: str | None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        behavior = behavior or "no_action"
        text = default_speech
        state = {
            "system_state": "idle",
            "expression": "neutral",
            "animation": "",
            "speech": None,
            "auto_revert_to_idle": False,
            "subtitle": "",
        }
        if behavior == "wake_up":
            state.update(
                {
                    "system_state": "idle",
                    "expression": "happy",
                    "animation": "wake_up",
                    "speech": text or "你回来了。",
                    "subtitle": "",
                    "auto_revert_to_idle": True,
                }
            )
        elif behavior == "look_at_user":
            state.update(
                {
                    "system_state": "idle",
                    "expression": "curious",
                    "animation": "",
                    "speech": None,
                }
            )
        elif behavior == "greet_once":
            state.update(
                {
                    "system_state": "idle",
                    "expression": "happy",
                    "animation": "wake_up",
                    "speech": text or "你回来了。",
                }
            )
        elif behavior == "curious":
            state.update(
                {
                    "system_state": "idle",
                    "expression": "curious",
                    "animation": "",
                    "speech": None,
                }
            )
        elif behavior == "focused":
            state.update({"system_state": "idle", "expression": "focused", "animation": "", "speech": None})
        elif behavior == "celebrate":
            state.update(
                {
                    "system_state": "idle",
                    "expression": "happy",
                    "animation": "happy",
                    "speech": text or "这次完成了。",
                }
            )
        elif behavior == "confused":
            state.update(
                {
                    "system_state": "error",
                    "expression": "confused",
                    "animation": "confused",
                    "speech": None,
                }
            )
        elif behavior == "become_sleepy":
            state.update(
                {
                    "system_state": "idle",
                    "expression": "sleepy",
                    "animation": "",
                }
            )
        elif behavior == "go_to_sleep":
            state.update({"system_state": "sleeping", "expression": "sleepy", "animation": ""})
        elif behavior == "return_idle":
            state.update({"system_state": "idle", "expression": "neutral", "animation": ""})
        elif behavior == "no_action":
            state["speech"] = None

        if not isinstance(payload, dict):
            payload = {}
        if payload.get("speech") is not None:
            state["speech"] = str(payload.get("speech")).strip()
        if payload.get("expression"):
            state["expression"] = str(payload.get("expression")).strip().lower()
        if payload.get("system_state"):
            state["system_state"] = str(payload.get("system_state")).strip().lower()
        if payload.get("animation"):
            state["animation"] = str(payload.get("animation")).strip()

        return state, {"behavior": behavior}

    def _manual_action_to_action(
        self,
        action_id: str,
        device_id: str,
        behavior: str,
        speech: str | None = None,
    ) -> CompanionAction:
        action = CompanionAction(
            action_id=action_id,
            event_id=action_id,
            device_id=device_id,
            behavior=behavior,
            system_state="idle",
            expression="neutral",
            animation="",
            priority=35,
            executed=False,
            suppressed=False,
        )
        if behavior == "wake_up":
            action.system_state = "idle"
            action.expression = "happy"
            action.animation = "wake_up"
            action.speech = speech or "你回来了。"
            self.state.system_state = "idle"
            self.state.expression = action.expression
            self.state.sleep_started_at = None
            self.state.mode = "companion"
        elif behavior == "look_at_user":
            action.system_state = "idle"
            action.expression = "curious"
            self.state.expression = "curious"
            self.state.system_state = "idle"
        elif behavior == "curious":
            action.system_state = "idle"
            action.expression = "curious"
            self.state.expression = "curious"
            self.state.system_state = "idle"
        elif behavior == "focused":
            action.system_state = "idle"
            action.expression = "focused"
            self.state.expression = "focused"
        elif behavior == "celebrate":
            action.system_state = "idle"
            action.expression = "happy"
            action.animation = "happy"
            action.speech = speech or "这次完成了。"
            self.state.expression = "happy"
            self.state.system_state = "idle"
        elif behavior == "confused":
            action.system_state = "error"
            action.expression = "confused"
            action.animation = "confused"
            self.state.expression = "confused"
            self.state.system_state = "error"
        elif behavior == "become_sleepy":
            action.system_state = "idle"
            action.expression = "sleepy"
            self.state.expression = "sleepy"
            self.state.system_state = "idle"
        elif behavior == "go_to_sleep":
            action.system_state = "sleeping"
            action.expression = "sleepy"
            self.state.expression = "sleepy"
            self.state.system_state = "sleeping"
            self.state.mode = "sleep"
            self.state.sleep_started_at = _iso_now(self.clock())
        elif behavior == "return_idle":
            action.system_state = "idle"
            action.expression = "neutral"
            self.state.expression = "neutral"
            self.state.system_state = "idle"

        if behavior in ACTIVE_BEHAVIORS:
            self.state.set_last_active_time(_iso_now(self.clock()), self.clock())
        self.state._last_action = action.to_dict()
        self.state._last_action_id = action.action_id
        self.state.updated_at = _iso_now(self.clock())
        return action
