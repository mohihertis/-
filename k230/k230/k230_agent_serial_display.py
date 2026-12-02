"""K230 AI companion display controller (CanMV IDE 临时运行）。

该脚本保留现有兼容协议：
- ping/state/assistant 与 JSON-Lines 回执 ack/pong
- id 对齐确认
- UART4 115200 8N1

新增：
- 状态模型拆分（系统状态 + 表现状态）
- 非阻塞动画主循环
- 错误安全回退
"""

import gc
import os
import sys
import time
import ujson

from machine import FPIOA, UART
from media.display import *
from media.media import *

try:
    from k230_companion_face import CompanionFace
except Exception as exc:
    print("FATAL: CompanionFace import failed")
    try:
        sys.print_exception(exc)
    except AttributeError:
        print("import error:", exc)
    raise


SCREEN_WIDTH = 640
SCREEN_HEIGHT = 480
BAUDRATE = 115200
MAX_BUFFER_BYTES = 12288
MAX_LOOP_CYCLES = 1800
LOOP_DELAY_MS = 20
MAX_IDEMPOTENT_IDS = 64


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
    uart.write((ujson.dumps(payload) + "\n").encode("utf-8"))


def _is_valid_state(state):
    return state in ("offline", "idle", "listening", "thinking", "speaking", "error", "sleeping")


def _is_valid_expression(expression):
    return expression in ("neutral", "curious", "happy", "focused", "confused", "sleepy")


def _is_valid_animation(animation):
    return animation in ("", "wake_up", "happy", "confused", "error", "blink")


def handle_message(face, uart, message):
    message_type = str(message.get("type", "")).strip().lower()
    message_id = str(message.get("id", str(_now_ms())))
    if not message_type:
        send_reply(uart, message_id, ok=False, error="missing_type")
        return

    if message_type == "ping":
        send_reply(uart, message_id, message_type="pong", ok=True)
        print("K230 received ping:", message_id)
        return

    if message_type == "state":
        state = message.get("state", "idle")
        expression = message.get("expression", None)
        text = message.get("text", "")
        if text is None:
            text = ""
        if not _is_valid_state(state):
            send_reply(uart, message_id, ok=False, error="unsupported_state")
            return
        if expression and not _is_valid_expression(expression):
            send_reply(uart, message_id, ok=False, error="unsupported_expression")
            return
        if expression:
            face.set_expression(expression)
        face.set_system_state(state)
        face.set_subtitle(text or "")
        send_reply(uart, message_id, ok=True)
        print("K230 serial state accepted:", state)
        return

    if message_type == "assistant":
        text = str(message.get("text", "")).strip()
        state = message.get("state", None)
        expression = message.get("expression", None)
        if not text:
            send_reply(uart, message_id, ok=False, error="empty_text")
            return
        if state and not _is_valid_state(state):
            send_reply(uart, message_id, ok=False, error="unsupported_state")
            return
        if expression and not _is_valid_expression(expression):
            send_reply(uart, message_id, ok=False, error="unsupported_expression")
            return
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
        return

    if message_type == "expression":
        expression = message.get("expression", "neutral")
        if not _is_valid_expression(expression):
            send_reply(uart, message_id, ok=False, error="unsupported_expression")
            return
        face.set_expression(expression)
        send_reply(uart, message_id, ok=True)
        return

    if message_type == "animation":
        animation = message.get("animation", "")
        if not animation:
            face.play_animation(None)
            send_reply(uart, message_id, ok=True)
            return
        if not _is_valid_animation(animation):
            send_reply(uart, message_id, ok=False, error="unsupported_animation")
            return
        face.play_animation(animation)
        send_reply(uart, message_id, ok=True)
        return

    if message_type == "sleep":
        face.set_system_state("sleeping")
        face.set_subtitle("进入休眠")
        send_reply(uart, message_id, ok=True)
        return

    if message_type == "wake":
        face.set_system_state("idle")
        face.set_subtitle("已唤醒")
        send_reply(uart, message_id, ok=True)
        return

    send_reply(uart, message_id, ok=False, error="unknown_command")


def run_display():
    uart = None
    canvas = None
    media_initialized = False
    loop_counter = 0
    tick_ms = _now_ms()
    loop_count = 0

    try:
        fpioa = FPIOA()
        fpioa.set_function(48, FPIOA.UART4_TXD)
        fpioa.set_function(49, FPIOA.UART4_RXD)
        print("K230 UART4 pin mux set")

        uart = UART(
            UART.UART4,
            baudrate=BAUDRATE,
            bits=UART.EIGHTBITS,
            parity=UART.PARITY_NONE,
            stop=UART.STOPBITS_ONE,
        )
        print("K230 UART4 opened")

        canvas = image.Image(SCREEN_WIDTH, SCREEN_HEIGHT, image.RGB888)
        Display.init(Display.ST7701, width=SCREEN_WIDTH, height=SCREEN_HEIGHT, to_ide=False)
        MediaManager.init()
        print("K230 display/media initialized")
        media_initialized = True

        face = CompanionFace(SCREEN_WIDTH, SCREEN_HEIGHT)
        print("K230 companion face instance created:", type(face).__name__)
        face.set_system_state("idle")
        face.set_subtitle("请在 Mac 控制窗口输入问题并发送。")
        face.render(canvas)
        print("K230 first render done")
        Display.show_image(canvas)
        print("K230 first frame shown")

        incoming = b""
        refresh_counter = 0
        processed_ids = []  # 幂等缓存，FIFO 淘汰
        print("K230 agent UART4 display started")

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
                        # 幂等检查：已处理的消息直接返回之前的 ACK
                        msg_id = str(message.get("id", ""))
                        if msg_id and msg_id in processed_ids:
                            msg_type = str(message.get("type", "")).strip().lower()
                            reply_type = "pong" if msg_type == "ping" else "ack"
                            send_reply(uart, msg_id, message_type=reply_type, ok=True)
                            print("K230 duplicate message skipped:", msg_id)
                            continue
                        try:
                            handle_message(face, uart, message)
                        except Exception as error:
                            print("K230 message handle error:", error)
                            try:
                                send_reply(uart, str(message.get("id", str(_now_ms()))), ok=False, error="handle_error")
                            except Exception:
                                pass
                        # 记录已处理 ID
                        if msg_id:
                            processed_ids.append(msg_id)
                            if len(processed_ids) > MAX_IDEMPOTENT_IDS:
                                processed_ids = processed_ids[-MAX_IDEMPOTENT_IDS:]

                face.update(_now_ms())
                need_frame = face.render_if_needed(canvas, uart_ready=True)
                if not need_frame and refresh_counter >= 50:
                    # 每 1s 强制重刷一次，避免显示链路偶发静默。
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
        print("K230 agent UART4 display stopped by IDE")
    except Exception as error:
        print("K230 agent UART4 display error:", error)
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
    print("K230 script entrypoint")
    os.exitpoint(os.EXITPOINT_ENABLE)
    run_display()
