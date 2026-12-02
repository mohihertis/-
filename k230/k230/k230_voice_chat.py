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
