#!/usr/bin/env python3
"""自包含单文件版：K1 按键语音对话（已内联 k230_companion_face）。"""

import time

SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480

COLOR_BACKGROUND = (16, 24, 39)
COLOR_SURFACE = (24, 34, 53)
COLOR_PANEL = (30, 42, 64)
COLOR_BORDER = (55, 70, 96)
COLOR_TEXT = (238, 244, 255)
COLOR_MUTED = (168, 181, 204)
COLOR_BLUE = (111, 124, 255)
COLOR_BLUE_LIGHT = (158, 117, 255)
COLOR_GREEN = (85, 201, 136)
COLOR_WHITE = (255, 255, 255)
COLOR_ERROR = (255, 100, 110)

SCREEN_CENTER_X = SCREEN_WIDTH // 2
SCREEN_CENTER_Y = 190
HEAD_RADIUS_OUTER = 96
HEAD_RADIUS_INNER = 82

SYSTEM_STATES = (
    "offline",
    "idle",
    "listening",
    "thinking",
    "speaking",
    "error",
    "sleeping",
)

EXPRESSION_STATES = (
    "neutral",
    "curious",
    "happy",
    "focused",
    "confused",
    "sleepy",
)

ANIMATION_DURATIONS = {
    "blink": 220,
    "happy": 1400,
    "confused": 1500,
    "wake_up": 1700,
    "error": 1800,
}

# 睡眠/唤醒过渡时长（毫秒）
SLEEP_TRANSITION_MS = 2000
WAKE_TRANSITION_MS = 1500

SYSTEM_STATE_MAP = {
    "waiting": "idle",
    "idle": "idle",
    "listening": "listening",
    "thinking": "thinking",
    "answering": "speaking",
    "speaking": "speaking",
    "error": "error",
    "sleeping": "sleeping",
}

SYSTEM_STATE_FALLBACK = "idle"
EXPRESSION_STATE_FALLBACK = "neutral"


def text_units(character):
    """近似宽度估计：ASCII 为 1，中文/全角按 2。"""
    return 1 if ord(character) < 128 else 2


def wrap_text(text, max_units, max_lines):
    text = "" if text is None else str(text)
    lines = []
    current = ""
    units = 0

    for character in text:
        if character == "\n":
            lines.append(current)
            current = ""
            units = 0
            if len(lines) >= max_lines:
                break
            continue

        char_units = text_units(character)
        if current and units + char_units > max_units:
            lines.append(current)
            current = character
            units = char_units
            if len(lines) >= max_lines:
                break
        else:
            current += character
            units += char_units

    if len(lines) < max_lines and current:
        lines.append(current)

    # 末尾省略号判断：用单位数而非字符数更准确
    if len(lines) >= max_lines:
        consumed_units = sum(text_units(c) for line in lines for c in line)
        total_units = sum(text_units(c) for c in text if c != "\n")
        if consumed_units < total_units and lines[-1]:
            # 为省略号腾位置
            while lines[-1] and text_units(lines[-1][-1]) + 2 > max_units:
                lines[-1] = lines[-1][:-1]
            if lines[-1]:
                lines[-1] = lines[-1][:-1] + "…"

    return lines


def _has_ticks_ms():
    return hasattr(time, "ticks_ms")


def _now_ms():
    if _has_ticks_ms():
        return int(time.ticks_ms())
    return int(time.time() * 1000)


def _ticks_diff(current_ms, start_ms):
    if _has_ticks_ms():
        return time.ticks_diff(current_ms, start_ms)
    return current_ms - start_ms


def normalize_system_state(value):
    normalized = str(value or SYSTEM_STATE_FALLBACK).strip().lower()
    if not normalized:
        return SYSTEM_STATE_FALLBACK
    preset = SYSTEM_STATE_MAP.get(normalized)
    if preset:
        return preset
    if normalized in SYSTEM_STATES:
        return normalized
    return SYSTEM_STATE_FALLBACK


def normalize_expression(value):
    normalized = str(value or EXPRESSION_STATE_FALLBACK).strip().lower()
    if not normalized:
        return EXPRESSION_STATE_FALLBACK
    if normalized in EXPRESSION_STATES:
        return normalized
    return EXPRESSION_STATE_FALLBACK


def _ensure_int(value, default):
    try:
        parsed = int(value)
    except Exception:
        return default
    if parsed < 0:
        return default
    return parsed


class _TinyRandom:
    """无需 random 模块的极简伪随机，避免兼容性差异。"""

    def __init__(self, seed=None):
        if seed is None:
            seed = _now_ms()
        seed = int(seed) & 0x7FFFFFFF
        seed ^= (seed << 13) & 0xFFFFFFFF
        seed ^= (seed >> 17)
        seed ^= (seed << 5) & 0xFFFFFFFF
        self.state = seed & 0x7FFFFFFF

    def randint(self, min_inclusive, max_inclusive):
        if max_inclusive < min_inclusive:
            return min_inclusive
        if max_inclusive == min_inclusive:
            return min_inclusive
        self.state = (1103515245 * self.state + 12345) & 0x7FFFFFFF
        span = max_inclusive - min_inclusive + 1
        return min_inclusive + (self.state % span)

    def choice(self, items):
        if not items:
            return None
        return items[self.randint(0, len(items) - 1)]


class CompanionFace:
    def __init__(self, screen_width=SCREEN_WIDTH, screen_height=SCREEN_HEIGHT):
        self.screen_width = screen_width
        self.screen_height = screen_height

        self.system_state = "offline"
        self.expression = "neutral"
        self.subtitle = "未检测到 Mac 指令"

        self._active_animation = None
        self._dirty = True
        self._animation_signature = ""

        self._blink_until = 0
        self._next_blink_at = 3000  # 初始延迟 3s，避免启动瞬间触发
        self._saccade_until = 0
        self._saccade_start = 0
        self._saccade_from = 0
        self._saccade_to = 0
        self._sleep_factor = 0.0
        self._wake_factor = 0.0
        self._next_render_ms = 0
        self._last_update_ms = 0

        self._rng = _TinyRandom()

    @property
    def dirty(self):
        return self._dirty

    def set_system_state(self, state):
        normalized = normalize_system_state(state)
        if normalized == self.system_state:
            return

        previous = self.system_state
        self.system_state = normalized

        if previous == "sleeping" and normalized != "sleeping":
            self.play_animation("wake_up")
            if not self.subtitle:
                self.subtitle = "已唤醒"
            # 唤醒后重置为基础表情，避免睡前表情残留
            if self.expression not in ("neutral", "happy"):
                self.set_expression("neutral")

        if normalized == "sleeping":
            self._sleep_factor = 1.0
            self._wake_factor = 0.0
            self._blink_until = 0
            self._next_blink_at = 0  # sleeping 状态下 blink 逻辑被跳过，此值不生效
            self._saccade_until = 0
            self._saccade_from = 0
            self._saccade_to = 0
            self._active_animation = None
        elif previous == "sleeping":
            self._wake_factor = 0.0
            self._sleep_factor = 0.0
            # 唤醒后重置眨眼计时，避免因 _next_blink_at=0 立即触发
            self._next_blink_at = _now_ms() + 2000

        if normalized == "error":
            self.play_animation("error")
            self.set_expression("confused")
            if not self.subtitle:
                self.subtitle = "系统异常，请稍后重试。"

        self._touch("set_system_state:%s->%s" % (previous, normalized))

    def set_expression(self, expression):
        normalized = normalize_expression(expression)
        if normalized == self.expression:
            return
        self.expression = normalized
        self._touch("set_expression:%s" % normalized)

    def set_subtitle(self, text):
        subtitle = str(text or "").strip()
        if subtitle == self.subtitle:
            return
        self.subtitle = subtitle
        self._touch("set_subtitle")

    def play_animation(self, name):
        if not name:
            if self._active_animation is not None:
                self._active_animation = None
                self._touch("animation_clear")
            return

        name = str(name or "").strip().lower()
        if name not in ANIMATION_DURATIONS:
            return

        now = _now_ms()
        if (
            self._active_animation is not None
            and self._active_animation.get("name") == name
            and _ticks_diff(now, self._active_animation["started_at"]) < ANIMATION_DURATIONS[name] // 3
        ):
            return

        self._active_animation = {
            "name": name,
            "started_at": now,
            "duration_ms": ANIMATION_DURATIONS[name],
        }
        self._touch("animation:%s" % name)

    def update(self, now_ms=None):
        if now_ms is None:
            now_ms = _now_ms()
        now_ms = _ensure_int(now_ms, 0)

        # 计算时间差（首次调用置 0，避免巨大跳变）
        if self._last_update_ms <= 0:
            delta_ms = 0
        else:
            delta_ms = _ticks_diff(now_ms, self._last_update_ms)
            if delta_ms < 0:
                delta_ms = 0
        self._last_update_ms = now_ms

        # 睡眠/唤醒衔接（基于真实时间）
        if self.system_state == "sleeping":
            if delta_ms > 0 and SLEEP_TRANSITION_MS > 0:
                self._sleep_factor = min(1.0, self._sleep_factor + delta_ms / SLEEP_TRANSITION_MS)
            if delta_ms > 0 and WAKE_TRANSITION_MS > 0:
                self._wake_factor = max(0.0, self._wake_factor - delta_ms / WAKE_TRANSITION_MS)
        else:
            if self._sleep_factor > 0.0 and delta_ms > 0 and SLEEP_TRANSITION_MS > 0:
                self._sleep_factor = max(0.0, self._sleep_factor - delta_ms / SLEEP_TRANSITION_MS * 2)
            if self._wake_factor > 0.0 and self._active_animation is None and delta_ms > 0 and WAKE_TRANSITION_MS > 0:
                self._wake_factor = max(0.0, self._wake_factor - delta_ms / WAKE_TRANSITION_MS)

        # 动画到期清理
        if self._active_animation is not None:
            elapsed = _ticks_diff(now_ms, self._active_animation["started_at"])
            duration = self._active_animation["duration_ms"]
            # wake_up 动画期间驱动 _wake_factor 从 0 增长到 1
            if self._active_animation["name"] == "wake_up" and duration > 0:
                progress = min(1.0, max(0.0, elapsed / duration))
                self._wake_factor = progress
            if elapsed >= duration:
                ended_name = self._active_animation["name"]
                self._active_animation = None
                if ended_name == "error" and self.system_state == "error":
                    self.set_system_state("idle")
                    self.set_expression("neutral")
                if ended_name == "wake_up":
                    self._wake_factor = 1.0
                self._touch("animation_end:%s" % ended_name)

        # 眨眼触发（时间间隔随机，非阻塞）
        if self.system_state not in ("sleeping", "offline"):
            if _ticks_diff(now_ms, self._next_blink_at) >= 0 and self._blink_until == 0:
                min_ms = 2600
                max_ms = 6400
                if self.system_state in ("thinking", "speaking"):
                    min_ms = 4700
                    max_ms = 9200
                if self.expression == "focused":
                    min_ms = 6500
                    max_ms = 11000
                if self._active_animation and self._active_animation["name"] in ("error", "confused", "happy", "wake_up"):
                    min_ms = 9999
                    max_ms = 9999

                self._blink_until = now_ms + 120
                self._next_blink_at = now_ms + min_ms + self._rng.randint(0, max(1, max_ms - min_ms))
                self._touch("blink_start")

            if self._blink_until and _ticks_diff(now_ms, self._blink_until) >= 0:
                self._blink_until = 0
        else:
            self._blink_until = 0

        # 轻微注视偏移
        if (
            self.system_state not in ("sleeping", "error", "thinking", "speaking")
            and _ticks_diff(now_ms, self._saccade_until) >= 0
            and self.expression in ("curious", "neutral", "happy")
            and self._active_animation is None
        ):
            if self._rng.randint(0, 100) < 12:
                self._saccade_from = self._saccade_to if self._saccade_until else 0
                self._saccade_to = self._rng.choice([-8, -6, 6, 8])
                self._saccade_start = now_ms
                self._saccade_until = now_ms + 700
                self._touch("saccade_start")

        if self._saccade_until and _ticks_diff(now_ms, self._saccade_until) >= 0:
            self._saccade_until = 0

        # 更新动态刷新周期
        need_animation = (
            self.system_state in ("thinking", "speaking")
            or self._active_animation is not None
            or self._blink_until > 0
            or self._saccade_until > 0
            or self._sleep_factor > 0.0
        )
        if need_animation:
            period = 80
            if self.system_state == "thinking":
                period = 120
            if self.system_state == "speaking":
                period = 70
            if self.system_state == "error":
                period = 180
            if self.system_state == "sleeping":
                period = 600
            if _ticks_diff(now_ms, self._next_render_ms) >= 0:
                self._next_render_ms = now_ms + period
                self._touch("tick")

        # 标记静态面板刷新标识，避免重复 draw
        signature = self._current_signature()
        if signature != self._animation_signature:
            self._animation_signature = signature
            self._touch("signature")

    def _current_signature(self):
        return "|".join(
            [
                self.system_state,
                self.expression,
                self.subtitle,
                str(self._active_animation["name"] if self._active_animation else ""),
                str(self._blink_until),
                str(self._saccade_until),
                str(self._sleep_factor),
                str(self._wake_factor),
                str(self._next_render_ms // 80),
            ]
        )

    def _touch(self, _reason):
        self._dirty = True

    def _mark_clean(self):
        self._dirty = False

    def render_if_needed(self, canvas, uart_ready=True):
        if not self._dirty:
            return False
        self.render(canvas, uart_ready=uart_ready)
        self._mark_clean()
        return True

    def render(self, canvas, uart_ready=True):
        now = _now_ms()
        params = self._compute_params(now)
        self._draw_face(canvas, params)
        self._draw_subtitle_panel(canvas)
        self._draw_footer(canvas, uart_ready)

    def _compute_params(self, now_ms):
        is_error = self.system_state == "error"
        is_sleeping = self.system_state == "sleeping"
        is_thinking = self.system_state == "thinking"
        is_speaking = self.system_state == "speaking"

        if is_sleeping:
            eye_base_open = 0.0 if self._sleep_factor > 0.75 else 0.28
        elif self.expression == "sleepy":
            eye_base_open = 0.46
        elif self.expression == "focused":
            eye_base_open = 0.92
        elif self.expression == "happy":
            eye_base_open = 0.98
        elif self.expression == "confused":
            eye_base_open = 0.84
        else:
            eye_base_open = 1.0

        if is_error:
            eye_base_open = 0.9

        if self._sleep_factor > 0:
            eye_base_open *= max(0.05, 1.0 - self._sleep_factor)

        if self._active_animation and self._active_animation["name"] == "wake_up":
            eye_base_open = max(eye_base_open, self._wake_factor)

        # blink 动画：根据动画进度驱动眨眼（覆盖自动眨眼）
        if self._active_animation and self._active_animation["name"] == "blink":
            elapsed = _ticks_diff(now_ms, self._active_animation["started_at"])
            duration = self._active_animation["duration_ms"]
            if duration > 0:
                progress = elapsed / duration
                # 前 40% 闭眼，后 60% 睁眼（对称的钟形）
                if progress < 0.5:
                    blink_ratio = 1.0 - (progress / 0.5)
                else:
                    blink_ratio = (progress - 0.5) / 0.5
                blink_ratio = min(1.0, max(0.0, blink_ratio))
            else:
                blink_ratio = 1.0
        elif is_sleeping:
            blink_ratio = 0.0 if self._sleep_factor > 0.65 else 0.2
        elif self._blink_until and _ticks_diff(self._blink_until, now_ms) > 0:
            remain = _ticks_diff(self._blink_until, now_ms)
            if remain > 80:
                # 闭眼阶段：remain 120→80，eye_open 从 1.0→0.0
                blink_ratio = (remain - 80) / 40.0
            elif remain < 60:
                # 睁眼阶段：remain 60→0，eye_open 从 0.0→1.0
                blink_ratio = (60 - remain) / 60.0
            else:
                # 中间 80→60ms：全闭
                blink_ratio = 0.0
            blink_ratio = min(1.0, max(0.0, blink_ratio))
        else:
            blink_ratio = 1.0

        if self._active_animation and self._active_animation["name"] == "confused":
            blink_ratio *= 0.94

        mouth_open = 0.0
        if is_speaking:
            phase = (now_ms // 170) % 4
            mouth_open = 0.18 + (phase % 2) * 0.18
            if self._active_animation and self._active_animation["name"] == "happy":
                mouth_open = min(1.0, mouth_open + 0.08)
        elif is_thinking:
            mouth_open = 0.10
        elif self.expression == "happy":
            mouth_open = 0.22
        elif self.expression == "focused":
            mouth_open = 0.06
        elif is_sleeping:
            mouth_open = 0.0

        eye_offset = 0
        if self._saccade_until and _ticks_diff(self._saccade_until, now_ms) > 0:
            total = _ticks_diff(self._saccade_until, self._saccade_start)
            if total <= 0:
                eye_offset = self._saccade_to
            else:
                progress = _ticks_diff(now_ms, self._saccade_start) / float(total)
                progress = min(1.0, max(0.0, progress))
                if progress < 0.45:
                    eye_offset = int(self._saccade_from + (self._saccade_to - self._saccade_from) * (progress / 0.45))
                elif progress > 0.8:
                    eye_offset = int(self._saccade_to * (1.0 - (progress - 0.8) / 0.2))
                else:
                    eye_offset = self._saccade_to

        if self._active_animation and self._active_animation["name"] == "confused":
            eye_offset += 6
        if self.system_state == "idle" and self.expression == "curious":
            eye_offset = max(-6, min(6, eye_offset + 2))
        if self.expression == "sleepy":
            eye_offset = int(eye_offset * 0.5)

        return {
            "is_error": is_error,
            "is_sleeping": is_sleeping,
            "is_thinking": is_thinking,
            "is_speaking": is_speaking,
            "eye_open": max(0.0, min(1.0, eye_base_open * blink_ratio)),
            "mouth_open": max(0.0, min(1.0, mouth_open)),
            "eye_offset": eye_offset,
        }

    def _draw_face(self, canvas, params):
        center_x = SCREEN_CENTER_X
        center_y = SCREEN_CENTER_Y

        canvas.draw_rectangle(0, 0, self.screen_width, self.screen_height, color=COLOR_BACKGROUND, fill=True)
        canvas.draw_rectangle(0, 0, self.screen_width, 56, color=COLOR_SURFACE, fill=True)
        canvas.draw_string_advanced(24, 13, 28, "K230 AI", color=COLOR_TEXT)
        canvas.draw_string_advanced(24, 20, 18, self._status_text(), color=COLOR_MUTED)

        canvas.draw_circle(center_x, center_y, HEAD_RADIUS_OUTER, color=COLOR_BLUE, fill=True)
        canvas.draw_circle(center_x, center_y, HEAD_RADIUS_INNER, color=COLOR_BLUE_LIGHT, fill=True)

        eye_y = center_y - 18
        eye_spacing = 36
        eye_radius = 8
        eye_x = params["eye_offset"]

        left_x = center_x - eye_spacing + eye_x
        right_x = center_x + eye_spacing + eye_x
        eye_style = 2 if params["is_error"] else 1
        self._draw_eye(canvas, left_x, eye_y, eye_radius, params["eye_open"], eye_style=eye_style)
        self._draw_eye(canvas, right_x, eye_y, eye_radius, params["eye_open"], eye_style=eye_style)

        if params["is_sleeping"]:
            canvas.draw_string_advanced(300, 276, 24, "zzz", color=COLOR_MUTED)
        elif params["is_error"]:
            canvas.draw_string_advanced(560, 278, 16, "!", color=COLOR_ERROR)

        if params["is_thinking"]:
            self._draw_thinking(canvas, _now_ms())
        if params["is_speaking"] or (self._active_animation and self._active_animation["name"] == "happy"):
            self._draw_mouth(canvas, center_y + 32, params["mouth_open"], speaking=True)
        else:
            self._draw_mouth(canvas, center_y + 30, params["mouth_open"], speaking=False)

    def _draw_eye(self, canvas, x, y, radius, open_ratio, eye_style=1):
        if open_ratio <= 0.13:
            canvas.draw_line(x - radius, y, x + radius, y, color=COLOR_WHITE, thickness=5)
            return

        scaled_radius = max(2, int(radius * (0.45 + 0.55 * open_ratio)))
        if eye_style == 2:
            canvas.draw_line(x - radius, y + 2, x + radius, y - 2, color=COLOR_WHITE, thickness=4)
            canvas.draw_line(x - radius, y - 2, x + radius, y + 2, color=COLOR_WHITE, thickness=4)
        else:
            canvas.draw_circle(x, y, scaled_radius, color=COLOR_WHITE, fill=True)

    def _draw_mouth(self, canvas, y, open_ratio, speaking=False):
        left = 288
        right = 350
        center_x = 319
        if speaking:
            amp = int(9 * open_ratio)
            canvas.draw_line(left, y + amp, center_x, y + amp + 2, color=COLOR_WHITE, thickness=4)
            canvas.draw_line(center_x, y + amp + 2, right, y + amp, color=COLOR_WHITE, thickness=4)
            return

        if open_ratio > 0.16:
            canvas.draw_line(left, y, center_x - 3, y, color=COLOR_WHITE, thickness=4)
            canvas.draw_line(center_x - 3, y, right, y + 11, color=COLOR_WHITE, thickness=4)
        else:
            canvas.draw_line(left, y + 7, right, y + 7, color=COLOR_WHITE, thickness=4)

    def _draw_thinking(self, canvas, now_ms):
        base_x = 286
        base_y = 278
        index = (now_ms // 260) % 3
        for offset in (0, 1, 2):
            x = base_x + offset * 24
            if index == offset:
                canvas.draw_circle(x, base_y, 5, color=COLOR_WHITE, fill=True)
            else:
                canvas.draw_circle(x, base_y, 3, color=COLOR_MUTED, fill=True)

    def _status_text(self):
        if self.system_state == "thinking":
            return "系统状态：正在思考"
        if self.system_state == "speaking":
            return "系统状态：回答中"
        if self.system_state == "listening":
            return "系统状态：监听中"
        if self.system_state == "sleeping":
            return "系统状态：休眠中"
        if self.system_state == "error":
            return "系统状态：异常"
        return "系统状态：待机"

    def _draw_subtitle_panel(self, canvas):
        subtitle_lines = wrap_text(self.subtitle, 46, 3)

        if self.system_state == "thinking":
            title = "正在思考…"
        elif self.system_state == "speaking":
            title = "模型回答"
        elif self.system_state == "sleeping":
            title = "正在休眠"
        elif self.system_state == "error":
            title = "系统异常"
        elif self.system_state == "listening":
            title = "监听中"
        else:
            title = "等待用户"

        canvas.draw_rectangle(24, 305, 592, 132, color=COLOR_PANEL, fill=True)
        canvas.draw_rectangle(24, 305, 592, 132, color=COLOR_BORDER, thickness=2, fill=False)
        canvas.draw_string_advanced(42, 319, 25, title, color=COLOR_TEXT)

        if not subtitle_lines:
            subtitle_lines = ["（无文字）"]
        line_y = 356
        for line in subtitle_lines:
            canvas.draw_string_advanced(42, line_y, 22, line, color=COLOR_MUTED)
            line_y += 30

    def _draw_footer(self, canvas, uart_ready):
        status = "UART4 115200｜"
        if uart_ready:
            status += "已连接"
        else:
            status += "未连接"
        status += "｜CanMV IDE 临时运行"
        canvas.draw_string_advanced(24, 451, 18, status, color=COLOR_MUTED)


# ==================== 语音对话运行入口 ====================

"""K230 语音对话入口：K1 按键触发录音 → 串口传 Mac → 文字回屏显示。

关键：录音期间保持显示与 MediaManager 不动（不 teardown、不重建显示），
只在 audio.open 前补一次 MediaManager.init()（对齐官方录音机例程），
录完不 deinit MediaManager，让显示继续复用。

协议：
- 入站 record（可选）：{"type":"record","id":"...","duration_s":3.0}
- 出站 audio_meta / audio_chunk / audio_end
仍兼容 ping/state/assistant/expression/animation/sleep/wake。
"""

import base64
import gc
import os
import sys
import time
import ujson

from machine import FPIOA, Pin, UART
from media.display import *
from media.media import *
import media.wave as wave
from media.pyaudio import *



SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480
BAUDRATE = 115200
MAX_BUFFER_BYTES = 12288
MAX_LOOP_CYCLES = 1800
LOOP_DELAY_MS = 20
MAX_IDEMPOTENT_IDS = 64

AUDIO_SAMPLE_RATE = 16000
AUDIO_CHANNELS = 1
AUDIO_CHUNK = 640
AUDIO_B64_PER_CHUNK = 6000

KEY1_PIN = 35


def _now_ms():
    if hasattr(time, "ticks_ms"):
        return int(time.ticks_ms())
    return int(time.time() * 1000)


def _ticks_diff(current_ms, start_ms):
    if hasattr(time, "ticks_diff"):
        return time.ticks_diff(current_ms, start_ms)
    return current_ms - start_ms


def _print_trace(error):
    try:
        sys.print_exception(error)
    except Exception:
        print("EXCEPTION:", error)


def send_reply(uart, message_id, message_type="ack", ok=True, error=None):
    payload = {"type": message_type, "id": message_id, "ok": ok}
    if error:
        payload["error"] = error
    try:
        uart.write((ujson.dumps(payload) + "\n").encode("utf-8"))
    except Exception as exc:
        print("K230 send_reply error:", exc)


def _is_valid_state(state):
    return state in ("offline", "idle", "listening", "thinking", "speaking", "error", "sleeping")


def _is_valid_expression(expression):
    return expression in ("neutral", "curious", "happy", "focused", "confused", "sleepy")


def _is_valid_animation(animation):
    return animation in ("", "wake_up", "happy", "confused", "error", "blink")


def _record_pcm(duration_s):
    """录音（显示保持活动，不 deinit MediaManager）。返回原始 PCM bytes。"""
    audio = None
    stream = None
    frames = []
    try:
        audio = PyAudio()
        audio.initialize(AUDIO_CHUNK)
        print("K230 pyaudio initialize ok")
        try:
            MediaManager.init()
            print("K230 MediaManager.init (audio) ok")
        except Exception as exc:
            print("K230 MediaManager.init (audio) skipped:", exc)
        stream = audio.open(
            format=paInt16,
            channels=AUDIO_CHANNELS,
            rate=AUDIO_SAMPLE_RATE,
            input=True,
            frames_per_buffer=AUDIO_CHUNK,
        )
        print("K230 pyaudio open ok")
        block_count = max(1, int(AUDIO_SAMPLE_RATE / AUDIO_CHUNK * float(duration_s)))
        print("K230 blocks:", block_count)
        for _ in range(block_count):
            os.exitpoint()
            frames.append(stream.read())
        return b"".join(frames)
    finally:
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if audio is not None:
            try:
                audio.terminate()
            except Exception:
                pass
        frames = []


def send_audio(uart, message_id, pcm_bytes):
    """把 PCM 分块 base64 发送：audio_meta -> audio_chunk*N -> audio_end。"""
    if not pcm_bytes:
        send_reply(uart, message_id, ok=False, error="empty_audio")
        return

    b64 = base64.b64encode(pcm_bytes).decode("ascii")
    total_chunks = (len(b64) + AUDIO_B64_PER_CHUNK - 1) // AUDIO_B64_PER_CHUNK

    meta = {
        "type": "audio_meta",
        "id": message_id,
        "sample_rate": AUDIO_SAMPLE_RATE,
        "channels": AUDIO_CHANNELS,
        "sample_width": 2,
        "total_bytes": len(pcm_bytes),
        "total_chunks": total_chunks,
    }
    uart.write((ujson.dumps(meta) + "\n").encode("utf-8"))

    for seq in range(total_chunks):
        chunk = b64[seq * AUDIO_B64_PER_CHUNK:(seq + 1) * AUDIO_B64_PER_CHUNK]
        msg = {"type": "audio_chunk", "id": message_id, "seq": seq, "data": chunk}
        uart.write((ujson.dumps(msg) + "\n").encode("utf-8"))
        os.exitpoint()

    end = {"type": "audio_end", "id": message_id, "total_chunks": total_chunks}
    uart.write((ujson.dumps(end) + "\n").encode("utf-8"))
    print("K230 audio sent: bytes=%d chunks=%d" % (len(pcm_bytes), total_chunks))


def start_recording(face, canvas, uart, message_id, duration_s):
    """录音主流程（不关显示）。返回 canvas（不变）。"""
    # 1) 准备提示
    try:
        face.set_system_state("listening")
        face.set_subtitle("准备录音…")
        face.render(canvas)
        Display.show_image(canvas)
    except Exception:
        pass
    time.sleep_ms(800)

    # 2) 录音（显示保持）
    pcm = None
    try:
        print("K230 recording start:", duration_s, "s")
        pcm = _record_pcm(duration_s)
        print("K230 recording done, bytes:", len(pcm))
    except Exception as exc:
        _print_trace(exc)
        pcm = None

    # 3) 思考中
    try:
        face.set_system_state("thinking")
        face.set_subtitle("正在思考…")
        face.render(canvas)
        Display.show_image(canvas)
    except Exception as exc:
        print("K230 render thinking error:", exc)

    # 4) 发音频
    if pcm is None:
        send_reply(uart, message_id, ok=False, error="record_error")
    else:
        send_audio(uart, message_id, pcm)

    return canvas


def handle_message(face, canvas, uart, message):
    """处理一条入站消息。返回 canvas（通常不变）。"""
    message_type = str(message.get("type", "")).strip().lower()
    message_id = str(message.get("id", str(_now_ms())))
    if not message_type:
        send_reply(uart, message_id, ok=False, error="missing_type")
        return canvas

    if message_type == "ping":
        send_reply(uart, message_id, message_type="pong", ok=True)
        print("K230 received ping:", message_id)
        return canvas

    if message_type == "record":
        duration_s = float(message.get("duration_s", 4.0))
        if duration_s <= 0 or duration_s > 15.0:
            send_reply(uart, message_id, ok=False, error="bad_duration")
            return canvas
        return start_recording(face, canvas, uart, message_id, duration_s)

    if message_type == "state":
        state = message.get("state", "idle")
        expression = message.get("expression", None)
        text = message.get("text", "")
        if text is None:
            text = ""
        if not _is_valid_state(state):
            send_reply(uart, message_id, ok=False, error="unsupported_state")
            return canvas
        if expression and not _is_valid_expression(expression):
            send_reply(uart, message_id, ok=False, error="unsupported_expression")
            return canvas
        if expression:
            face.set_expression(expression)
        face.set_system_state(state)
        face.set_subtitle(text or "")
        send_reply(uart, message_id, ok=True)
        print("K230 serial state accepted:", state)
        return canvas

    if message_type == "assistant":
        text = str(message.get("text", "")).strip()
        state = message.get("state", None)
        expression = message.get("expression", None)
        if not text:
            send_reply(uart, message_id, ok=False, error="empty_text")
            return canvas
        if state and not _is_valid_state(state):
            send_reply(uart, message_id, ok=False, error="unsupported_state")
            return canvas
        if expression and not _is_valid_expression(expression):
            send_reply(uart, message_id, ok=False, error="unsupported_expression")
            return canvas
        if state:
            face.set_system_state(state)
        else:
            face.set_system_state("speaking")
        if expression:
            face.set_expression(expression)
        else:
            face.set_expression("focused")
        face.set_subtitle(text)
        send_reply(uart, message_id, ok=True)
        print("K230 accepted assistant text length:", len(text))
        return canvas

    if message_type == "expression":
        expression = message.get("expression", "neutral")
        if not _is_valid_expression(expression):
            send_reply(uart, message_id, ok=False, error="unsupported_expression")
            return canvas
        face.set_expression(expression)
        send_reply(uart, message_id, ok=True)
        return canvas

    if message_type == "animation":
        animation = message.get("animation", "")
        if not animation:
            face.play_animation(None)
            send_reply(uart, message_id, ok=True)
            return canvas
        if not _is_valid_animation(animation):
            send_reply(uart, message_id, ok=False, error="unsupported_animation")
            return canvas
        face.play_animation(animation)
        send_reply(uart, message_id, ok=True)
        return canvas

    if message_type == "sleep":
        face.set_system_state("sleeping")
        face.set_subtitle("进入休眠")
        send_reply(uart, message_id, ok=True)
        return canvas

    if message_type == "wake":
        face.set_system_state("idle")
        face.set_subtitle("已唤醒")
        send_reply(uart, message_id, ok=True)
        return canvas

    send_reply(uart, message_id, ok=False, error="unknown_command")
    return canvas


def run_display():
    uart = None
    canvas = None
    media_initialized = False
    loop_counter = 0
    tick_ms = _now_ms()
    loop_count = 0
    key1 = None

    try:
        fpioa = FPIOA()
        fpioa.set_function(48, FPIOA.UART4_TXD)
        fpioa.set_function(49, FPIOA.UART4_RXD)
        fpioa.set_function(KEY1_PIN, FPIOA.GPIO35)
        print("K230 UART4 pin mux set + KEY1 GPIO35")

        uart = UART(
            UART.UART4,
            baudrate=BAUDRATE,
            bits=UART.EIGHTBITS,
            parity=UART.PARITY_NONE,
            stop=UART.STOPBITS_ONE,
        )
        print("K230 UART4 opened")

        key1 = Pin(KEY1_PIN, Pin.IN, pull=Pin.PULL_UP, drive=7)
        print("K230 KEY1 button ready")

        canvas = image.Image(SCREEN_WIDTH, SCREEN_HEIGHT, image.RGB888)
        Display.init(Display.ST7701, width=SCREEN_WIDTH, height=SCREEN_HEIGHT, to_ide=False)
        MediaManager.init()
        media_initialized = True
        print("K230 display/media initialized")

        face = CompanionFace(SCREEN_WIDTH, SCREEN_HEIGHT)
        print("K230 companion face instance created:", type(face).__name__)
        face.set_system_state("idle")
        face.set_subtitle("按下 K1 开始语音对话。")
        face.render(canvas)
        print("K230 first render done")
        Display.show_image(canvas)
        print("K230 first frame shown")

        incoming = b""
        refresh_counter = 0
        processed_ids = []
        last_key_state = 1
        key_down_at = 0
        print("K230 voice chat UART4 started")

        while True:
            os.exitpoint()
            try:
                loop_count += 1
                refresh_counter += 1
                if loop_count % 50 == 0:
                    now_ms = _now_ms()
                    if _ticks_diff(now_ms, tick_ms) >= 1000:
                        print("K230 loop heartbeat:", loop_count)
                        tick_ms = now_ms

                if key1 is not None:
                    key_state = key1.value()
                    if key_state == 0 and last_key_state == 1:
                        key_down_at = _now_ms()
                    elif key_state == 0 and last_key_state == 0:
                        if _ticks_diff(_now_ms(), key_down_at) >= 30:
                            print("K230 KEY1 pressed, start recording")
                            canvas = start_recording(face, canvas, uart, str(_now_ms()), 4.0)
                            key_down_at = _now_ms() + 2000
                    last_key_state = key_state

                chunk = uart.read(512)
                if chunk:
                    incoming += chunk
                    if len(incoming) > MAX_BUFFER_BYTES:
                        incoming = b""
                        print("K230 UART buffer reset: oversized payload")

                    while b"\n" in incoming:
                        line, incoming = incoming.split(b"\n", 1)
                        if not line:
                            continue
                        try:
                            message = ujson.loads(line.decode("utf-8"))
                        except Exception as error:
                            print("K230 UART message parse error:", error)
                            continue
                        msg_id = str(message.get("id", ""))
                        if msg_id and msg_id in processed_ids:
                            msg_type = str(message.get("type", "")).strip().lower()
                            reply_type = "pong" if msg_type == "ping" else "ack"
                            send_reply(uart, msg_id, message_type=reply_type, ok=True)
                            print("K230 duplicate message skipped:", msg_id)
                            continue
                        try:
                            canvas = handle_message(face, canvas, uart, message)
                        except Exception as error:
                            print("K230 message handle error:", error)
                            try:
                                send_reply(uart, str(message.get("id", str(_now_ms()))), ok=False, error="handle_error")
                            except Exception:
                                pass
                        if msg_id:
                            processed_ids.append(msg_id)
                            if len(processed_ids) > MAX_IDEMPOTENT_IDS:
                                processed_ids = processed_ids[-MAX_IDEMPOTENT_IDS:]

                face.update(_now_ms())
                need_frame = face.render_if_needed(canvas, uart_ready=True)
                if not need_frame and refresh_counter >= 50:
                    need_frame = True
                    refresh_counter = 0
                if need_frame:
                    try:
                        Display.show_image(canvas)
                    except Exception as error:
                        print("K230 display flush error:", error)

                loop_counter += 1
                if loop_counter >= MAX_LOOP_CYCLES:
                    gc.collect()
                    loop_counter = 0

                time.sleep_ms(LOOP_DELAY_MS)
            except KeyboardInterrupt:
                raise
            except Exception as error:
                print("K230 loop error:")
                _print_trace(error)
                gc.collect()

    except KeyboardInterrupt:
        print("K230 voice chat stopped by IDE")
    except Exception as error:
        print("K230 voice chat error:", error)
        _print_trace(error)
    finally:
        if uart is not None:
            try:
                uart.deinit()
            except Exception:
                pass

        try:
            Display.deinit()
        except Exception:
            pass

        os.exitpoint(os.EXITPOINT_ENABLE_SLEEP)
        time.sleep_ms(100)
        if media_initialized:
            try:
                MediaManager.deinit()
            except Exception:
                pass


if __name__ == "__main__":
    print("K230 voice chat entrypoint")
    os.exitpoint(os.EXITPOINT_ENABLE)
    run_display()
