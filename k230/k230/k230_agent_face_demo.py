"""CanMV IDE temporary demo for a K230D AI agent face.

This script is intentionally self-contained and uses mock text. It validates
the 640x480 display, Chinese text rendering, lightweight facial animation, and
clean IDE interruption before the desktop LLM controller is connected.
"""

import gc
import os
import time

from media.display import *
from media.media import *


SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480
# The physical LCD only needs a refresh when the visible state changes.  The
# main loop remains responsive to CanMV IDE's Stop button without pushing a
# continuous 640x480 framebuffer over USB.
LOOP_INTERVAL_MS = 100
DEMO_CYCLE_MS = 16000

COLOR_BACKGROUND = (16, 24, 39)
COLOR_SURFACE = (24, 34, 53)
COLOR_PANEL = (30, 42, 64)
COLOR_BORDER = (55, 70, 96)
COLOR_TEXT = (238, 244, 255)
COLOR_MUTED = (168, 181, 204)
COLOR_PURPLE = (111, 124, 255)
COLOR_PURPLE_LIGHT = (158, 117, 255)
COLOR_GREEN = (85, 201, 136)
COLOR_WHITE = (255, 255, 255)

MOCK_QUESTION = "今天你可以帮我做什么？"
MOCK_ANSWER = "你好！我是你的K230智能伙伴，可以连接服务器大模型，陪你聊天、整理信息并展示设备状态。"


def text_units(character):
    """Approximate display width: ASCII is half-width, CJK is full-width."""
    if ord(character) < 128:
        return 1
    return 2


def wrap_text(text, max_units, max_lines):
    lines = []
    current = ""
    current_units = 0

    for character in text:
        if character == "\n":
            lines.append(current)
            current = ""
            current_units = 0
        else:
            character_units = text_units(character)
            if current and current_units + character_units > max_units:
                lines.append(current)
                current = character
                current_units = character_units
            else:
                current += character
                current_units += character_units

        if len(lines) >= max_lines:
            break

    if len(lines) < max_lines and current:
        lines.append(current)

    if len(lines) == max_lines:
        consumed = "".join(lines)
        if len(consumed) < len(text) and len(lines[-1]) > 1:
            lines[-1] = lines[-1][:-1] + "…"

    return lines


def draw_header(canvas, connected=True):
    canvas.draw_rectangle(0, 0, SCREEN_WIDTH, 56, color=COLOR_SURFACE, fill=True)
    canvas.draw_string_advanced(24, 13, 28, "K230 AI", color=COLOR_TEXT)

    dot_color = COLOR_GREEN if connected else COLOR_MUTED
    canvas.draw_circle(498, 28, 6, color=dot_color, fill=True)
    link_text = "IDE 已连接" if connected else "等待连接"
    canvas.draw_string_advanced(514, 16, 22, link_text, color=COLOR_MUTED)


def draw_robot_face(canvas, state):
    center_x = 320
    center_y = 190

    # Soft two-layer robot head. The geometry is cheap enough for CanMV.
    canvas.draw_circle(center_x, center_y, 96, color=COLOR_PURPLE, fill=True)
    canvas.draw_circle(center_x, center_y, 82, color=COLOR_PURPLE_LIGHT, fill=True)

    eye_y = center_y - 18
    left_x = center_x - 32
    right_x = center_x + 32

    if state == "idle":
        canvas.draw_circle(left_x, eye_y, 8, color=COLOR_WHITE, fill=True)
        canvas.draw_circle(right_x, eye_y, 8, color=COLOR_WHITE, fill=True)
        canvas.draw_line(center_x - 15, center_y + 28, center_x + 15, center_y + 28, color=COLOR_WHITE, thickness=5)

    elif state == "thinking":
        canvas.draw_circle(left_x, eye_y, 7, color=COLOR_WHITE, fill=True)
        canvas.draw_circle(right_x, eye_y, 7, color=COLOR_WHITE, fill=True)
        for dot_index in range(3):
            canvas.draw_circle(center_x - 22 + dot_index * 22, center_y + 30,
                               5, color=COLOR_WHITE, fill=True)

    elif state == "answering":
        canvas.draw_line(left_x - 9, eye_y + 3, left_x, eye_y - 3, color=COLOR_WHITE, thickness=5)
        canvas.draw_line(left_x, eye_y - 3, left_x + 9, eye_y + 3, color=COLOR_WHITE, thickness=5)
        canvas.draw_line(right_x - 9, eye_y + 3, right_x, eye_y - 3, color=COLOR_WHITE, thickness=5)
        canvas.draw_line(right_x, eye_y - 3, right_x + 9, eye_y + 3, color=COLOR_WHITE, thickness=5)
        canvas.draw_line(center_x - 19, center_y + 24, center_x - 8, center_y + 34, color=COLOR_WHITE, thickness=5)
        canvas.draw_line(center_x - 8, center_y + 34, center_x + 8, center_y + 34, color=COLOR_WHITE, thickness=5)
        canvas.draw_line(center_x + 8, center_y + 34, center_x + 19, center_y + 24, color=COLOR_WHITE, thickness=5)


def draw_message_panel(canvas, state, visible_answer):
    canvas.draw_rectangle(24, 305, 592, 132, color=COLOR_PANEL, fill=True)
    canvas.draw_rectangle(24, 305, 592, 132, color=COLOR_BORDER, thickness=2, fill=False)

    if state == "idle":
        status_text = "等待你的问题"
    elif state == "thinking":
        status_text = "正在思考…"
    else:
        status_text = "回答完成"

    canvas.draw_string_advanced(42, 319, 25, status_text, color=COLOR_TEXT)

    if state == "idle":
        lines = wrap_text("你：" + MOCK_QUESTION, 46, 2)
    elif state == "thinking":
        lines = wrap_text("正在连接服务器大模型，请稍候。", 46, 2)
    else:
        lines = wrap_text(visible_answer, 46, 3)

    line_y = 356
    for line in lines:
        canvas.draw_string_advanced(42, line_y, 22, line, color=COLOR_MUTED)
        line_y += 30


def draw_footer(canvas):
    canvas.draw_string_advanced(24, 451, 18, "CanMV IDE 临时演示｜点击停止即可退出", color=COLOR_MUTED)


def demo_state(elapsed_ms):
    phase_ms = elapsed_ms % DEMO_CYCLE_MS

    if phase_ms < 3200:
        return "idle", ""
    if phase_ms < 7600:
        return "thinking", ""

    return "answering", MOCK_ANSWER


def run_demo():
    canvas = None
    media_initialized = False
    previous_state = None

    try:
        canvas = image.Image(SCREEN_WIDTH, SCREEN_HEIGHT, image.RGB888)
        # The ST7701 is the actual K230D LCD.  Keeping to_ide disabled avoids a
        # second, continuous full-frame USB stream while debugging.
        Display.init(Display.ST7701, width=SCREEN_WIDTH,
                     height=SCREEN_HEIGHT, to_ide=False)
        MediaManager.init()
        media_initialized = True

        started_at = time.ticks_ms()
        print("K230 agent face demo started")

        while True:
            os.exitpoint()
            elapsed_ms = time.ticks_diff(time.ticks_ms(), started_at)
            state, visible_answer = demo_state(elapsed_ms)

            if state != previous_state:
                canvas.clear()
                canvas.draw_rectangle(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT,
                                      color=COLOR_BACKGROUND, fill=True)
                draw_header(canvas, connected=True)
                draw_robot_face(canvas, state)
                draw_message_panel(canvas, state, visible_answer)
                draw_footer(canvas)
                Display.show_image(canvas)

                print("K230 agent state:", state)
                previous_state = state
                gc.collect()

            time.sleep_ms(LOOP_INTERVAL_MS)

    except KeyboardInterrupt:
        print("K230 agent face demo stopped by IDE")
    except BaseException as error:
        print("K230 agent face demo error:", error)
    finally:
        try:
            Display.deinit()
        except BaseException:
            pass

        os.exitpoint(os.EXITPOINT_ENABLE_SLEEP)
        time.sleep_ms(100)

        if media_initialized:
            try:
                MediaManager.deinit()
            except BaseException:
                pass


if __name__ == "__main__":
    os.exitpoint(os.EXITPOINT_ENABLE)
    run_demo()
