"""CanMV IDE 本地演示：通过时间驱动展示 CompanionFace 行为。"""

import os
import time

from media.display import *
from media.media import *

try:
    from k230_companion_face import CompanionFace
except Exception as exc:
    print("FATAL: CompanionFace import failed")
    import sys
    try:
        sys.print_exception(exc)
    except AttributeError:
        print("import error:", exc)
    raise


SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480
LOOP_INTERVAL_MS = 80
DEMO_STAGES = [
    ("startup", {"system_state": "idle", "expression": "neutral", "subtitle": "启动中…", "duration_ms": 1400}),
    ("idle", {"system_state": "idle", "expression": "neutral", "subtitle": "你好，准备就绪。", "duration_ms": 1600}),
    ("blink", {"system_state": "idle", "expression": "neutral", "animation": "blink", "subtitle": "自然眨眼", "duration_ms": 1700}),
    ("curious", {"system_state": "idle", "expression": "curious", "subtitle": "正在观察…", "duration_ms": 2500}),
    ("focused", {"system_state": "thinking", "expression": "focused", "subtitle": "正在专注思考。", "duration_ms": 2400}),
    ("thinking", {"system_state": "thinking", "expression": "neutral", "subtitle": "请稍候，模型正在处理。", "duration_ms": 2800}),
    ("happy", {"system_state": "idle", "expression": "happy", "animation": "happy", "subtitle": "收到积极反馈，开心。", "duration_ms": 1800}),
    ("speaking", {"system_state": "speaking", "expression": "happy", "subtitle": "这是一个本地演示回复。", "duration_ms": 2500}),
    ("confused", {"system_state": "idle", "expression": "confused", "animation": "confused", "subtitle": "小幅困惑表情演示。", "duration_ms": 1800}),
    ("sleepy", {"system_state": "idle", "expression": "sleepy", "subtitle": "进入困倦状态。", "duration_ms": 2200}),
    ("sleeping", {"system_state": "sleeping", "expression": "sleepy", "subtitle": "休眠中...", "duration_ms": 2600}),
    ("wake_up", {"system_state": "idle", "expression": "happy", "animation": "wake_up", "subtitle": "正在唤醒…", "duration_ms": 1800}),
    ("error", {"system_state": "error", "expression": "confused", "subtitle": "错误提示：演示状态恢复。", "duration_ms": 1800}),
    ("idle", {"system_state": "idle", "expression": "neutral", "subtitle": "演示结束，进入持续待机。", "duration_ms": 999999}),
]


def apply_scene(face, scene):
    face.set_system_state(scene["system_state"])
    face.set_expression(scene["expression"])
    if scene.get("subtitle"):
        face.set_subtitle(scene["subtitle"])
    if scene.get("animation"):
        face.play_animation(scene["animation"])
    else:
        face.play_animation(None)


def run_demo():
    media_initialized = False
    canvas = None

    try:
        canvas = image.Image(SCREEN_WIDTH, SCREEN_HEIGHT, image.RGB888)
        Display.init(Display.ST7701, width=SCREEN_WIDTH, height=SCREEN_HEIGHT, to_ide=False)
        MediaManager.init()
        media_initialized = True

        face = CompanionFace(SCREEN_WIDTH, SCREEN_HEIGHT)
        stage_index = 0
        stage_started = time.ticks_ms()
        apply_scene(face, DEMO_STAGES[stage_index][1])
        print("K230 companion face demo started:", DEMO_STAGES[0][0])

        while True:
            os.exitpoint()
            now = time.ticks_ms()
            elapsed = time.ticks_diff(now, stage_started)

            scene_name, scene = DEMO_STAGES[stage_index]
            if elapsed >= scene["duration_ms"]:
                stage_index = min(stage_index + 1, len(DEMO_STAGES) - 1)
                stage_started = now
                scene_name = DEMO_STAGES[stage_index][0]
                apply_scene(face, DEMO_STAGES[stage_index][1])
                print("K230 demo stage:", scene_name)
                if scene_name == "idle":
                    face.set_system_state("idle")

            face.update(now)
            if face.render_if_needed(canvas, uart_ready=True):
                Display.show_image(canvas)

            if stage_index >= len(DEMO_STAGES) - 1:
                time.sleep_ms(120)
            else:
                time.sleep_ms(LOOP_INTERVAL_MS)

    except KeyboardInterrupt:
        print("K230 companion face demo stopped by IDE")
    except BaseException as error:
        print("K230 companion face demo error:", error)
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
