"""Minimal K230D LCD stability test for temporary CanMV IDE execution.

The screen is drawn exactly once and is not streamed back to the IDE.  This
separates physical LCD stability from continuous framebuffer transfer and
animation.  Stop it with CanMV IDE's Stop button; nothing is persisted.
"""

import gc
import os
import time

from media.display import *
from media.media import *


SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480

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


def draw_static_screen(canvas):
    canvas.clear()
    canvas.draw_rectangle(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT,
                          color=COLOR_BACKGROUND, fill=True)

    canvas.draw_rectangle(0, 0, SCREEN_WIDTH, 56,
                          color=COLOR_SURFACE, fill=True)
    canvas.draw_string_advanced(24, 13, 28, "K230 AI", color=COLOR_TEXT)
    canvas.draw_circle(498, 28, 6, color=COLOR_GREEN, fill=True)
    canvas.draw_string_advanced(514, 16, 22, "IDE 已连接", color=COLOR_MUTED)

    center_x = 320
    center_y = 190
    canvas.draw_circle(center_x, center_y, 96,
                       color=COLOR_PURPLE, fill=True)
    canvas.draw_circle(center_x, center_y, 82,
                       color=COLOR_PURPLE_LIGHT, fill=True)
    canvas.draw_circle(center_x - 32, center_y - 18, 8,
                       color=COLOR_WHITE, fill=True)
    canvas.draw_circle(center_x + 32, center_y - 18, 8,
                       color=COLOR_WHITE, fill=True)
    canvas.draw_line(center_x - 18, center_y + 25,
                     center_x - 7, center_y + 35,
                     color=COLOR_WHITE, thickness=5)
    canvas.draw_line(center_x - 7, center_y + 35,
                     center_x + 7, center_y + 35,
                     color=COLOR_WHITE, thickness=5)
    canvas.draw_line(center_x + 7, center_y + 35,
                     center_x + 18, center_y + 25,
                     color=COLOR_WHITE, thickness=5)

    canvas.draw_rectangle(24, 305, 592, 132,
                          color=COLOR_PANEL, fill=True)
    canvas.draw_rectangle(24, 305, 592, 132,
                          color=COLOR_BORDER, thickness=2, fill=False)
    canvas.draw_string_advanced(42, 319, 25, "显示稳定性测试",
                                color=COLOR_TEXT)
    canvas.draw_string_advanced(42, 358, 22,
                                "如果此画面持续显示，物理屏幕链路正常。",
                                color=COLOR_MUTED)
    canvas.draw_string_advanced(42, 390, 22,
                                "下一步接入本地窗口和服务器大模型。",
                                color=COLOR_MUTED)
    canvas.draw_string_advanced(24, 451, 18,
                                "CanMV IDE 临时运行｜未烧录",
                                color=COLOR_MUTED)


def run_test():
    media_initialized = False

    try:
        canvas = image.Image(SCREEN_WIDTH, SCREEN_HEIGHT, image.RGB888)
        # Keep the pixels on the physical ST7701 LCD only.  Disabling IDE
        # framebuffer streaming is the key variable in this stability test.
        Display.init(Display.ST7701, width=SCREEN_WIDTH,
                     height=SCREEN_HEIGHT, to_ide=False)
        MediaManager.init()
        media_initialized = True

        draw_static_screen(canvas)
        Display.show_image(canvas)
        del canvas
        gc.collect()

        print("K230 static LCD test started")
        heartbeat = 0
        while True:
            os.exitpoint()
            time.sleep_ms(1000)
            heartbeat += 1
            if heartbeat % 10 == 0:
                print("K230 static LCD alive:", heartbeat, "seconds")
                gc.collect()

    except KeyboardInterrupt:
        print("K230 static LCD test stopped by IDE")
    except BaseException as error:
        print("K230 static LCD test error:", error)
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
    run_test()
