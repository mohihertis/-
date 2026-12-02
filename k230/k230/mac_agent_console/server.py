#!/usr/bin/env python3
"""Local controller for the K230 Agent Console.

Only Python's standard library is used.  The server hosts the local web UI,
proxies GET /health and POST /generate to the configured LLM service, and
sends newline-delimited JSON to the K230 over the CH342 UART4 channel.
"""

from __future__ import annotations

import argparse
import base64
import copy
import glob
import json
import mimetypes
import os
import re
import select
import shlex
import struct
import subprocess
import sys
import termios
import threading
import time
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib import error, request
from urllib import parse

from mac_agent_console.core.model_gateway import ModelGateway
from mac_agent_console.companion.engine import CompanionEngine
from mac_agent_console.providers.base import ModelGenerationRequest
from mac_agent_console.providers.openai_provider import parse_openai_spec as parse_openai_spec_provider
from mac_agent_console.errors import AppError
from mac_agent_console.providers.openai_provider import OpenAICompatProvider as _OpenAICompatProvider


APP_ROOT = Path(__file__).resolve().parent
STATIC_ROOT = APP_ROOT / "static"
GPU2_LLM_URL = ""
OPENAI_LLM_URL = "openai://"
GPU2_SSH_HOST = os.environ.get("K230_GPU2_SSH_HOST", "")
GPU2_MODEL = os.environ.get("K230_GPU2_MODEL", "")
OPENAI_API_KEY = os.environ.get("K230_OPENAI_API_KEY", os.environ.get("OPENAI_API_KEY", "")).strip()
OPENAI_DEFAULT_BASE_URL = os.environ.get("K230_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_DEFAULT_MODEL = os.environ.get("K230_OPENAI_MODEL", "")
DEFAULT_LLM_URL = os.environ.get("K230_LLM_BASE_URL", GPU2_LLM_URL)
MAX_BODY_BYTES = 64 * 1024
MAX_SERIAL_LINE_BYTES = 12 * 1024
MODEL_GATEWAY = ModelGateway()
TURN_STATUS_ACCEPTED = "accepted"
TURN_STATUS_MODEL_RUNNING = "model_running"
TURN_STATUS_DEVICE_RUNNING = "device_running"
TURN_STATUS_COMPLETED = "completed"
TURN_STATUS_FAILED = "failed"
TURN_STATUS_CANCELLED = "cancelled"
TURN_TERMINAL_STATUSES = {TURN_STATUS_COMPLETED, TURN_STATUS_FAILED, TURN_STATUS_CANCELLED}
TURN_MAX_EVENTS = 48
TURN_MAX_STORES = 200
TURN_SYNC_TIMEOUT_SECONDS = 120.0
TURN_MAX_COMPANION_EVENTS = 20
COMPANION_ENGINE = CompanionEngine()

TURN_LOCK = threading.Lock()
TURN_STATES: dict[str, dict[str, Any]] = {}
TURN_CANCEL_EVENTS: dict[str, threading.Event] = {}
TURN_DEFAULT_PROVIDER_ID = "gpu2-default"


def _turn_id() -> str:
    return f"turn_{uuid.uuid4().hex[:18]}"


def _turn_snapshot(turn_id: str) -> dict[str, Any] | None:
    with TURN_LOCK:
        raw = TURN_STATES.get(turn_id)
        if not raw:
            return None
        return copy.deepcopy(raw)


def _touch_turn(turn_id: str, updates: dict[str, Any] | None = None) -> None:
    with TURN_LOCK:
        state = TURN_STATES.get(turn_id)
        if not state:
            return
        if updates:
            state.update(copy.deepcopy(updates))
        state["updated_at"] = utc_timestamp()


def _set_turn_status(turn_id: str, status: str, **updates: Any) -> None:
    payload = {"status": status}
    payload.update(updates)
    _touch_turn(turn_id, payload)


def _append_turn_event(turn_id: str, event_type: str, payload: dict[str, Any] | None = None) -> None:
    event = {
        "type": event_type,
        "time": utc_timestamp(),
        "payload": payload or {},
    }
    with TURN_LOCK:
        state = TURN_STATES.get(turn_id)
        if not state:
            return
        state_events = state.setdefault("events", [])
        state_events.append(event)
        if len(state_events) > TURN_MAX_EVENTS:
            state["events"] = state_events[-TURN_MAX_EVENTS:]
        state["updated_at"] = event["time"]


def _append_turn_store(turn_id: str, state: dict[str, Any]) -> None:
    with TURN_LOCK:
        TURN_STATES[turn_id] = copy.deepcopy(state)
        if len(TURN_STATES) > TURN_MAX_STORES:
            overflow_ids = sorted(
                [
                    (item[1].get("updated_at", ""), item[0])
                    for item in TURN_STATES.items()
                    if item[0] != turn_id
                ],
                key=lambda item: item[0],
            )
            for _, victim_id in overflow_ids[: len(TURN_STATES) - TURN_MAX_STORES]:
                TURN_STATES.pop(victim_id, None)
                TURN_CANCEL_EVENTS.pop(victim_id, None)


def _is_turn_cancelled(turn_id: str) -> bool:
    cancel_event = TURN_CANCEL_EVENTS.get(turn_id)
    if cancel_event is None:
        return False
    return bool(cancel_event.is_set())


def _cleanup_turn_runtime(turn_id: str) -> None:
    TURN_CANCEL_EVENTS.pop(turn_id, None)


def _parse_int(value: Any, *, default: int, min_value: int, max_value: int, name: str) -> int:
    if value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是整数") from exc
    if parsed < min_value or parsed > max_value:
        raise ValueError(f"{name} 超出范围（{min_value}~{max_value}）")
    return parsed


def _parse_float(value: Any, *, default: float, min_value: float, max_value: float, name: str) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是数字") from exc
    if parsed < min_value or parsed > max_value:
        raise ValueError(f"{name} 超出范围（{min_value}~{max_value}）")
    return parsed


def _build_turn_payload(request_payload: dict[str, Any]) -> dict[str, Any]:
    prompt = str(request_payload.get("prompt", "")).strip()
    if not prompt:
        raise ValueError("prompt 不能为空")

    provider_id = str(request_payload.get("provider_id", "")).strip()
    if not provider_id:
        server_url = request_payload.get("server_url", DEFAULT_LLM_URL)
        provider_id = _derive_provider_id(server_url)
    provider_id = provider_id.strip()

    generation = request_payload.get("generation", {})
    if not isinstance(generation, dict):
        raise ValueError("generation 必须是对象")
    generation_max_new_tokens = _parse_int(
        generation.get("max_new_tokens", request_payload.get("max_new_tokens")),
        default=256,
        min_value=1,
        max_value=1024,
        name="max_new_tokens",
    )
    generation_temperature = _parse_float(
        generation.get("temperature", 0.3),
        default=0.3,
        min_value=0.0,
        max_value=2.0,
        name="temperature",
    )
    generation_top_p = _parse_float(
        generation.get("top_p", 0.9),
        default=0.9,
        min_value=0.0,
        max_value=1.0,
        name="top_p",
    )

    display = request_payload.get("display", {})
    if not isinstance(display, dict):
        raise ValueError("display 必须是对象")

    serial_port = serial_payload_port(request_payload)
    baudrate = serial_payload_baudrate(request_payload) if serial_port else None
    send_to_device = bool(display.get("send_to_device", True) if display else True)

    model_name = ""
    openai_api_key = ""
    if provider_id == "openai-default":
        model_name = resolve_openai_model(request_payload, OPENAI_DEFAULT_MODEL)
        openai_api_key = resolve_openai_api_key(request_payload)

    return {
        "turn_id": _turn_id(),
        "prompt": prompt,
        "provider_id": provider_id,
        "openai_model": model_name,
        "max_new_tokens": generation_max_new_tokens,
        "temperature": generation_temperature,
        "top_p": generation_top_p,
        "serial_port": serial_port,
        "baudrate": baudrate if baudrate is not None else 115200,
        "send_to_device": send_to_device,
        "openai_api_key": openai_api_key,
    }


def _init_turn_state(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "turn_id": payload["turn_id"],
        "status": TURN_STATUS_ACCEPTED,
        "provider_id": payload["provider_id"],
        "prompt": payload["prompt"],
        "provider": None,
        "model": None,
        "answer": None,
        "requested_provider": payload["provider_id"],
        "model_ms": None,
        "device_ms": None,
        "total_ms": None,
        "thinking_delivery": None,
        "error": None,
        "device_delivery": {
            "requested": bool(payload.get("serial_port")),
            "delivered": False,
            "acked": False,
            "bytes": 0,
            "error": None,
        },
        "created_at": utc_timestamp(),
        "updated_at": utc_timestamp(),
        "events": [],
        "generation": {
            "max_new_tokens": payload["max_new_tokens"],
            "temperature": payload["temperature"],
            "top_p": payload["top_p"],
        },
        "device": {
            "serial_port": payload["serial_port"],
            "baudrate": payload["baudrate"],
            "send_to_device": payload["send_to_device"],
        },
        "companion": {
            "enabled": True,
            "delivery_requested": bool(payload.get("serial_port")),
            "last_action": None,
            "events": [],
            "delivery": [],
        },
    }


def _companion_event_id(turn_id: str, event_type: str) -> str:
    return f"{turn_id}:{event_type}:{uuid.uuid4().hex[:12]}"


def _append_companion_turn_event(
    turn_id: str,
    action: Any,
    companion_payload: dict[str, Any],
) -> None:
    with TURN_LOCK:
        state = TURN_STATES.get(turn_id)
        if not state:
            return
        companion = state.setdefault(
            "companion",
            {
                "enabled": True,
                "delivery_requested": False,
                "last_action": None,
                "events": [],
                "delivery": [],
            },
        )
        action_dict = action.to_dict() if hasattr(action, "to_dict") else {}
        companion["last_action"] = copy.deepcopy(action_dict)
        events = companion.setdefault("events", [])
        events.append(
            {
                "time": utc_timestamp(),
                "event": companion_payload.get("type", ""),
                "payload": companion_payload,
                "action": copy.deepcopy(action_dict),
            }
        )
        if len(events) > TURN_MAX_COMPANION_EVENTS:
            companion["events"] = events[-TURN_MAX_COMPANION_EVENTS:]
        state["updated_at"] = utc_timestamp()


def _send_companion_delivery(
    turn_id: str,
    task: dict[str, Any],
    action: Any,
    session: Any = None,
) -> list[dict[str, Any]]:
    """使用单个串口会话批量下发 companion 产生的所有消息。

    先收集所有需要发送的消息（state / expression / animation），
    然后在一次 SerialSession 中依次发送，避免反复开关串口。
    单条失败不影响其他条。

    如果传入 session（SerialSession 实例），则复用该连接，
    适用于需要和其他消息批量发送的场景。
    """
    deliveries: list[dict[str, Any]] = []
    if not (task.get("send_to_device") and task.get("serial_port")):
        return deliveries

    serial_port = str(task["serial_port"])
    baudrate = int(task.get("baudrate", 115200))
    wait_seconds = 1.8

    # 收集待发送项：(message_type, values_dict)
    pending: list[tuple[str, dict[str, Any]]] = []
    if action.system_state:
        payload = {"state": action.system_state}
        if action.speech:
            payload["text"] = action.speech
        pending.append(("state", payload))
    if action.expression and action.expression != action.system_state:
        pending.append(("expression", {"expression": action.expression}))
    if action.animation:
        pending.append(("animation", {"animation": action.animation}))

    if not pending:
        return deliveries

    def _do_send(sess: Any) -> None:
        for message_type, values in pending:
            try:
                message = device_message(message_type, **values)
                msg_id = message.get("id")
                result = sess.send_message(message, wait_seconds=wait_seconds)
                deliveries.append(
                    {
                        "type": message_type,
                        "message_id": msg_id,
                        "payload": values,
                        "delivery": result,
                    }
                )
            except Exception as exc:
                deliveries.append(
                    {
                        "type": message_type,
                        "message_id": None,
                        "payload": values,
                        "delivery": {"ok": False, "error": str(exc)},
                    }
                )

    owns_session = session is None
    try:
        if owns_session:
            session = SerialSession(serial_port, baudrate)
            session._open()
        _do_send(session)
    except Exception as exc:
        # 串口打开失败，给所有待发项标记同样的错误
        if not deliveries:
            for message_type, values in pending:
                deliveries.append(
                    {
                        "type": message_type,
                        "message_id": None,
                        "payload": values,
                        "delivery": {"ok": False, "error": f"串口打开失败: {exc}"},
                    }
                )
    finally:
        if owns_session and session is not None:
            session._close()

    with TURN_LOCK:
        state = TURN_STATES.get(turn_id)
        if state is not None:
            companion = state.setdefault("companion", {})
            companion_delivery = companion.setdefault("delivery", [])
            companion_delivery.extend(copy.deepcopy(deliveries))
            if len(companion_delivery) > TURN_MAX_COMPANION_EVENTS:
                companion["delivery"] = companion_delivery[-TURN_MAX_COMPANION_EVENTS:]
            state["updated_at"] = utc_timestamp()
            state.setdefault("companion", {})["delivery_requested"] = True

    return deliveries


def _apply_companion_event(
    turn_id: str,
    task: dict[str, Any],
    event_type: str,
    source: str = "turn",
    payload: dict[str, Any] | None = None,
    session: Any = None,
) -> Any:
    if payload is None:
        payload = {}
    event = {
        "event_id": _companion_event_id(turn_id, event_type),
        "device_id": "k230-default",
        "type": event_type,
        "source": source,
        "timestamp": utc_timestamp(),
        "payload": dict(payload),
    }
    action = COMPANION_ENGINE.process_event(event)
    _append_companion_turn_event(
        turn_id,
        action,
        {
            "type": event_type,
            "source": source,
            "payload": dict(payload),
            "action": action.behavior,
            "suppressed": bool(action.suppressed),
            "suppression_reason": action.suppression_reason,
        },
    )

    deliveries = _send_companion_delivery(turn_id, task, action, session=session)
    if deliveries:
        _append_companion_turn_event(
            turn_id,
            action,
            {
                "type": f"{event_type}.delivery",
                "source": source,
                "count": len(deliveries),
            },
        )
    return action


def _turn_execute(task: dict[str, Any]) -> None:
    turn_id = task["turn_id"]
    total_start = time.monotonic()
    _append_turn_event(turn_id, "turn.accepted", {"provider_id": task["provider_id"]})
    _apply_companion_event(turn_id, task, "turn_started", "turn")

    provider = None
    try:
        if task["provider_id"] == "openai-default":
            provider = MODEL_GATEWAY.resolve_provider_by_id(
                "openai-default",
                model_name=task["openai_model"],
                api_key=task["openai_api_key"],
            )
        else:
            provider = MODEL_GATEWAY.resolve_provider_by_id(task["provider_id"])

        if _is_turn_cancelled(turn_id):
            _set_turn_status(turn_id, TURN_STATUS_CANCELLED)
            _append_turn_event(turn_id, "turn.cancelled", {"reason": "用户取消"})
            _apply_companion_event(
                turn_id,
                task,
                "turn_cancelled",
                "turn",
                {"reason": "用户取消"},
            )
            return

        _set_turn_status(
            turn_id,
            TURN_STATUS_MODEL_RUNNING,
            provider=provider.provider_id,
            model=task.get("openai_model", provider.model),
        )
        _append_turn_event(turn_id, "model.started", {"provider": provider.kind})

        request_ctx = ModelGenerationRequest(
            prompt=task["prompt"],
            max_new_tokens=task["max_new_tokens"],
            temperature=task["temperature"],
            top_p=task["top_p"],
            api_key=task["openai_api_key"],
            openai_model=task["openai_model"],
        )
        model_result = provider.generate(request_ctx)

        if _is_turn_cancelled(turn_id):
            _set_turn_status(turn_id, TURN_STATUS_CANCELLED)
            _append_turn_event(turn_id, "turn.cancelled", {"reason": "用户取消"})
            _apply_companion_event(
                turn_id,
                task,
                "turn_cancelled",
                "turn",
                {"reason": "用户取消"},
            )
            return

        _set_turn_status(
            turn_id,
            TURN_STATUS_DEVICE_RUNNING if task["send_to_device"] and task["serial_port"] else TURN_STATUS_COMPLETED,
            answer=model_result.text,
            model=model_result.model,
            model_ms=model_result.latency_ms,
        )
        _append_turn_event(
            turn_id,
            "model.completed",
            {
                "model": model_result.model,
                "latency_ms": model_result.latency_ms,
            },
        )

        device_delivery = {
            "requested": bool(task["serial_port"]),
            "delivered": False,
            "acked": False,
            "bytes": 0,
            "error": None,
        }

        if task["send_to_device"] and task["serial_port"]:
            try:
                device_start = time.monotonic()
                _append_turn_event(turn_id, "device.started", {"serial_port": task["serial_port"]})
                # 用同一个 SerialSession 发送 turn_completed 表情 + assistant 文本，
                # 避免反复开关串口造成延迟和丢包。
                with SerialSession(task["serial_port"], task["baudrate"]) as session:
                    _apply_companion_event(
                        turn_id, task, "turn_completed", "turn", session=session,
                    )
                    answer_msg = device_message(
                        "assistant",
                        text=model_result.text,
                        state="speaking",
                        expression="focused",
                    )
                    answer_delivery = session.send_message(answer_msg, wait_seconds=2.0)
                answer_ack = answer_delivery.get("ack") or {}
                answer_acked = bool(answer_ack.get("ok", False))
                answer_delivered = bool(answer_delivery.get("ok") and answer_acked)
                answer_error = None
                if not answer_delivered and not answer_error:
                    if not answer_delivery.get("ok"):
                        answer_error = "设备串口写入失败或超时"
                    elif not answer_acked:
                        answer_error = "设备未返回成功 ACK"
                device_delivery.update(
                    {
                        "delivered": answer_delivered,
                        "acked": answer_acked,
                        "bytes": int(answer_delivery.get("bytes", 0)),
                        "error": answer_error,
                    }
                )
            except Exception as exc:  # keep task output available to user even when device fails.
                device_delivery.update({"error": str(exc), "delivered": False, "acked": False})
                _append_turn_event(turn_id, "device.failed", {"error": str(exc)})
            else:
                _append_turn_event(
                    turn_id,
                    "device.completed",
                    {
                        "delivered": bool(device_delivery.get("delivered")),
                        "acked": bool(device_delivery.get("acked")),
                        "bytes": int(device_delivery.get("bytes", 0)),
                    },
                )
                device_delivery["ms"] = int((time.monotonic() - device_start) * 1000)
        else:
            # 不请求设备下发时，也触发 turn_completed 行为（只更新本地状态，不下发）
            _apply_companion_event(turn_id, task, "turn_completed", "turn")

        _touch_turn(
            turn_id,
            {
                "status": TURN_STATUS_COMPLETED if _is_turn_cancelled(turn_id) is False else TURN_STATUS_CANCELLED,
                "device_ms": device_delivery.get("ms", 0),
                "device_delivery": device_delivery,
                "total_ms": int((time.monotonic() - total_start) * 1000),
            },
        )
        _append_turn_event(
            turn_id,
            "turn.completed",
            {
                "status": _turn_snapshot(turn_id).get("status"),
                "model": model_result.model,
            },
        )
    except AppError as exc:
        _set_turn_status(
            turn_id,
            TURN_STATUS_FAILED,
            error={
                "code": exc.code,
                "message": exc.message,
                "retryable": bool(exc.retryable),
                "details": dict(exc.details or {}),
            },
        )
        _append_turn_event(turn_id, "turn.failed", {"code": exc.code, "message": exc.message})
        _apply_companion_event(
            turn_id,
            task,
            "turn_failed",
            "turn",
            {"code": exc.code, "message": exc.message, "details": exc.details},
        )
    except Exception as exc:
        _set_turn_status(
            turn_id,
            TURN_STATUS_FAILED,
            error={"code": "INTERNAL_ERROR", "message": str(exc), "retryable": False, "details": {}},
        )
        _append_turn_event(turn_id, "turn.failed", {"code": "INTERNAL_ERROR", "message": str(exc)})
        _apply_companion_event(
            turn_id,
            task,
            "turn_failed",
            "turn",
            {"code": "INTERNAL_ERROR", "message": str(exc)},
        )
    finally:
        state = _turn_snapshot(turn_id)
        if state is not None and state.get("status") not in TURN_TERMINAL_STATUSES:
            _set_turn_status(turn_id, TURN_STATUS_COMPLETED)
        _cleanup_turn_runtime(turn_id)


def _derive_provider_id(server_url: str | None) -> str:
    normalized = normalize_base_url(server_url)
    if normalized == GPU2_LLM_URL:
        return "gpu2-default"
    if normalized.startswith(OPENAI_LLM_URL):
        return "openai-default"
    return TURN_DEFAULT_PROVIDER_ID


def _start_turn(task: dict[str, Any]) -> str:
    state = _init_turn_state(task)
    _append_turn_store(task["turn_id"], state)
    _append_turn_event(task["turn_id"], "turn.accepted", {"provider_id": task["provider_id"]})

    # 先做最小校验，避免创建即进入线程中的“已知错误”。
    if task["provider_id"] == "openai-default":
        if not task.get("openai_api_key"):
            raise AppError("MODEL_AUTH_FAILED", "未配置 OpenAI API Key，请设置 K230_OPENAI_API_KEY 或在页面填写 API Key", status_code=401)
    elif task["provider_id"] != "gpu2-default":
        raise AppError("INVALID_REQUEST", f"不支持的 provider_id：{task['provider_id']}", status_code=400)

    TURN_CANCEL_EVENTS[task["turn_id"]] = threading.Event()
    thread = threading.Thread(
        target=_turn_execute,
        args=(copy.deepcopy(task),),
        daemon=True,
    )
    thread.start()
    return task["turn_id"]


def _wait_turn_sync(
    turn_id: str,
    timeout_seconds: float = TURN_SYNC_TIMEOUT_SECONDS,
    poll_interval: float = 0.2,
) -> dict[str, Any]:
    start = time.monotonic()
    while time.monotonic() - start < timeout_seconds:
        state = _turn_snapshot(turn_id)
        if state is not None:
            if state.get("status") in TURN_TERMINAL_STATUSES:
                return state
        time.sleep(poll_interval)

    raise TimeoutError("任务执行超时，请稍后通过 turn_id 查询结果")


def _build_generate_turn_payload(request_json: dict[str, Any]) -> dict[str, Any]:
    prompt = str(request_json.get("prompt", "")).strip()
    if not prompt:
        raise ValueError("请输入问题")

    base_url = normalize_base_url(request_json.get("server_url"))
    serial_port = serial_payload_port(request_json)
    baudrate = serial_payload_baudrate(request_json)
    max_new_tokens = min(max(int(request_json.get("max_new_tokens", 256)), 1), 1024)

    model_prompt = (
        "任务：作为运行在K230智能展示窗口中的AI伙伴回答用户。回答会同时显示在Mac控制窗口和K230的640x480小屏幕。\n"
        "规则：只输出最终中文答案；内容简洁自然；不要复述任务或规则；不要输出Assistant、User、助手等角色标签；"
        "不要质疑或否认K230设备与当前场景。\n"
        f"用户问题：{prompt}\n"
        "最终答案："
    )

    return {
        "prompt": model_prompt,
        "server_url": base_url,
        "serial_port": serial_port,
        "baudrate": baudrate,
        "generation": {
            "max_new_tokens": max_new_tokens,
        },
        "display": {
            "send_to_device": bool(serial_port),
        },
    }


# This helper executes on the model server. The vLLM key never leaves that
# machine: it is used only for the loopback request, and only sanitized JSON
# is printed back through SSH.
GPU2_REMOTE_HELPER = r'''
import glob
import json
import re
import sys
from urllib import request

config = json.load(sys.stdin)
service_pid = None
for cmdline_path in glob.glob("/proc/[0-9]*/cmdline"):
    try:
        cmdline = open(cmdline_path, "rb").read()
    except OSError:
        continue
    if b"vllm-omni" in cmdline and b"--port\x008099" in cmdline:
        service_pid = cmdline_path.split("/")[2]
        break

if service_pid is None:
    raise RuntimeError("GPU2 service process was not found")

environment = {}
with open("/proc/" + service_pid + "/environ", "rb") as handle:
    for item in handle.read().split(b"\0"):
        if b"=" in item:
            key, value = item.split(b"=", 1)
            environment[key] = value

api_key = environment.get(b"VLLM_API_KEY", b"").decode("utf-8")
if not api_key:
    raise RuntimeError("GPU2 service API key was not found")

headers = {
    "Accept": "application/json",
    "Authorization": "Bearer " + api_key,
}

if config["action"] == "health":
    api_request = request.Request(
        "http://127.0.0.1:8099/v1/models",
        headers=headers,
        method="GET",
    )
    with request.urlopen(api_request, timeout=15) as response:
        result = json.load(response)
    model_ids = [item.get("id") for item in result.get("data", [])]
    print(json.dumps({
        "status": "ok",
        "model_loaded": config["model"] in model_ids,
        "model": config["model"],
        "gpu_index": 2,
        "cuda_count": 1,
        "provider": "GPU2 vLLM-Omni",
    }, ensure_ascii=False))
elif config["action"] == "generate":
    body = {
        "model": config["model"],
        "messages": [{"role": "user", "content": config["prompt"]}],
        "max_tokens": config["max_new_tokens"],
        "temperature": 0.3,
        "modalities": ["text"],
    }
    headers["Content-Type"] = "application/json"
    api_request = request.Request(
        "http://127.0.0.1:8099/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with request.urlopen(api_request, timeout=180) as response:
        result = json.load(response)

    answer = ""
    for choice in result.get("choices", []):
        content = choice.get("message", {}).get("content", "")
        if isinstance(content, str) and content.strip():
            answer = content
            break
    answer = re.sub(r"^\s*<think>.*?</think>\s*", "", answer, flags=re.DOTALL).strip()
    print(json.dumps({
        "text": answer,
        "used_prompt": config["prompt"],
        "model": result.get("model", config["model"]),
    }, ensure_ascii=False))
else:
    raise ValueError("Unsupported GPU2 action")
'''


def utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def normalize_base_url(value: Optional[str]) -> str:
    base_url = (value or DEFAULT_LLM_URL).strip().rstrip("/")
    if base_url == GPU2_LLM_URL:
        return base_url
    if base_url.startswith(OPENAI_LLM_URL):
        return base_url
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("服务器地址必须是 GPU2 模型标识、openai://，或以 http:// / https:// 开头")
    return base_url


def parse_openai_spec(base_url: str) -> tuple[str, str]:
    if not base_url.startswith(OPENAI_LLM_URL):
        raise ValueError("OpenAI 地址必须以 openai:// 开头")
    try:
        return parse_openai_spec_provider(base_url)
    except AppError as exc:
        # Keep compatibility with legacy error type for existing tests / callers.
        raise ValueError(str(exc)) from exc


def resolve_openai_api_key(payload: dict[str, Any]) -> str:
    candidate = (
        payload.get("openai_api_key")
        or payload.get("api_key")
        or payload.get("apiKey")
        or ""
    )
    if isinstance(candidate, str):
        api_key = candidate.strip()
    else:
        api_key = str(candidate).strip()

    if api_key:
        return api_key
    if OPENAI_API_KEY:
        return OPENAI_API_KEY
    raise RuntimeError("未配置 OpenAI API Key，请设置 K230_OPENAI_API_KEY 或在页面填写 API Key")


def resolve_openai_model(payload: dict[str, Any], fallback: str) -> str:
    candidate = (
        payload.get("openai_model")
        or payload.get("model_name")
        or payload.get("model")
        or ""
    )
    if isinstance(candidate, str):
        model = candidate.strip()
    else:
        model = str(candidate).strip()
    return model or fallback


def build_openai_headers(api_key: str) -> dict[str, str]:
    """Build headers for multiple OpenAI-compatible providers.

    Some providers (including some gateway wrappers) also accept x-api-key in
    addition to Authorization. We keep both for better compatibility.
    """

    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
        "X-API-Key": api_key,
        "Content-Type": "application/json",
    }


def openai_request(
    base_url: str,
    model: str,
    prompt: str,
    max_new_tokens: int,
    api_key: str,
    timeout: float = 180.0,
) -> dict[str, Any]:
    api_key = api_key.strip()
    if not api_key:
        raise RuntimeError("未配置 OpenAI API Key，请设置 K230_OPENAI_API_KEY 或在页面填写 API Key")
    provider = _OpenAICompatProvider(base_url=base_url, model=model, api_key=api_key)
    response = provider.generate(
        ModelGenerationRequest(
            prompt=prompt,
            max_new_tokens=max_new_tokens,
            temperature=0.3,
            top_p=0.9,
            timeout=timeout,
            api_key=api_key,
        )
    )
    return {
        "text": response.text,
        "used_prompt": response.used_prompt,
        "model": response.model,
        "provider": "OpenAI",
    }


def openai_health(base_url: str, model: str, api_key: str) -> dict[str, Any]:
    api_key = api_key.strip()
    if not api_key:
        raise RuntimeError("未配置 OpenAI API Key，请设置 K230_OPENAI_API_KEY 或在页面填写 API Key")

    api_key = api_key.strip()
    if not api_key:
        raise RuntimeError("未配置 OpenAI API Key，请设置 K230_OPENAI_API_KEY 或在页面填写 API Key")
    provider = _OpenAICompatProvider(base_url=base_url, model=model, api_key=api_key)
    result = provider.health()
    # Keep legacy field for existing UI behavior and tests.
    result["provider"] = "OpenAI v1"
    return result


def gpu2_request(
    action: str,
    prompt: str = "",
    max_new_tokens: int = 256,
    timeout: float = 200.0,
) -> dict[str, Any]:
    remote_command = "python3 -c " + shlex.quote(GPU2_REMOTE_HELPER)
    completed = subprocess.run(
        [
            "/usr/bin/ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=8",
            GPU2_SSH_HOST,
            remote_command,
        ],
        input=json.dumps(
            {
                "action": action,
                "prompt": prompt,
                "max_new_tokens": max_new_tokens,
                "model": GPU2_MODEL,
            },
            ensure_ascii=False,
        ),
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "SSH request failed"
        raise RuntimeError("GPU2 模型请求失败：" + detail[-800:])
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GPU2 模型返回了无效 JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError("GPU2 模型返回格式错误")
    return result


def request_json(
    url: str,
    method: str = "GET",
    payload: Optional[dict[str, Any]] = None,
    timeout: float = 90.0,
) -> tuple[int, dict[str, Any]]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = request.Request(url, data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            return response.status, parsed
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"detail": raw or str(exc)}
        return exc.code, parsed


def serial_candidates() -> list[dict[str, Any]]:
    patterns = (
        "/dev/cu.wchusbserial*",
        "/dev/cu.usbserial*",
        "/dev/cu.SLAB_USBtoUART*",
        "/dev/cu.usbmodem*",
    )
    paths: list[str] = []
    for pattern in patterns:
        paths.extend(glob.glob(pattern))

    # CanMV IDE uses the native K230 USB CDC port.  On current macOS builds the
    # CH342 dual UART may also be exposed as cu.usbmodem*, so reject only the
    # known native IDE naming pattern rather than every usbmodem device.
    unique_paths = sorted(
        path for path in set(paths)
        if not path.startswith("/dev/cu.usbmodem0010000001")
    )
    results = []
    for index, path in enumerate(unique_paths):
        results.append(
            {
                "path": path,
                "label": "CH342 串口 {}".format(index + 1),
                "recommended": index == len(unique_paths) - 1,
            }
        )
    return results


def baud_constant(baudrate: int) -> int:
    supported = {
        9600: termios.B9600,
        19200: termios.B19200,
        38400: termios.B38400,
        57600: termios.B57600,
        115200: termios.B115200,
    }
    if baudrate not in supported:
        raise ValueError("当前仅支持波特率：9600、19200、38400、57600、115200")
    return supported[baudrate]


def validate_serial_path(path: str) -> str:
    if not path.startswith("/dev/cu."):
        raise ValueError("串口必须是 /dev/cu.* 设备")
    if path.startswith("/dev/cu.usbmodem0010000001"):
        raise ValueError("该端口属于 CanMV IDE，请选择 CH342 提供的另一个串口")
    if not os.path.exists(path):
        raise ValueError("串口不存在，请检查 J3 Type-C 数据线")
    return path


def serial_payload_port(payload: dict[str, Any]) -> str:
    """兼容旧字段名；优先使用 serial_port。

    一些旧版本前端会传 port；某些自定义脚本会传 baud。
    """

    return str(payload.get("serial_port", "")).strip() or str(payload.get("port", "")).strip()


def serial_payload_baudrate(payload: dict[str, Any], fallback: int = 115200) -> int:
    raw = payload.get("baudrate", payload.get("baud", fallback))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError("波特率必须是整数")
    return value


def serial_exchange(
    path: str,
    baudrate: int,
    message: dict[str, Any],
    wait_seconds: float = 1.5,
) -> dict[str, Any]:
    """单条消息的串口交互（向后兼容）。内部使用 SerialSession。"""
    results = serial_batch_exchange(path, baudrate, [message], wait_seconds=wait_seconds)
    return results[0] if results else {"ok": False, "bytes": 0, "ack": None, "port": path}


class SerialSession:
    """串口连接会话：一次打开，发送多条消息，等待各自 ACK，最后关闭。

    相比反复调用 serial_exchange，优势：
    - 只 open/close 一次，避免重复设置 termios 和 flush
    - 多条消息共享同一个读取缓冲区，不会因 flush 丢上一条的 ACK
    - 写-读流水线更高效
    """

    def __init__(self, path: str, baudrate: int):
        self.path = validate_serial_path(path)
        self.baudrate = baudrate
        self._fd: int | None = None
        self._received = bytearray()

    def __enter__(self) -> "SerialSession":
        self._open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._close()

    def _open(self) -> None:
        if self._fd is not None:
            return
        fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            speed = baud_constant(self.baudrate)
            attrs = termios.tcgetattr(fd)
            attrs[0] = 0
            attrs[1] = 0
            attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
            attrs[3] = 0
            attrs[4] = speed
            attrs[5] = speed
            attrs[6][termios.VMIN] = 0
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            termios.tcflush(fd, termios.TCIOFLUSH)
            self._fd = fd
        except Exception:
            os.close(fd)
            raise

    def _close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def send_message(self, message: dict[str, Any], wait_seconds: float = 1.5) -> dict[str, Any]:
        """发送一条消息并等待对应 ACK。

        返回格式与 serial_exchange 一致：{ok, bytes, ack, port}
        """
        if self._fd is None:
            raise RuntimeError("SerialSession 未打开")

        encoded = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(encoded) > MAX_SERIAL_LINE_BYTES:
            raise ValueError("发送内容过长，超过串口单包限制")

        # 写入
        view = memoryview(encoded)
        total_written = 0
        write_deadline = time.monotonic() + 2.0
        while total_written < len(encoded):
            if time.monotonic() >= write_deadline:
                raise TimeoutError("串口写入超时")
            _, writable, _ = select.select([], [self._fd], [], 0.2)
            if not writable:
                continue
            total_written += os.write(self._fd, view[total_written:])

        # 读取对应 ACK（匹配 id）
        ack = None
        msg_id = message.get("id")
        read_deadline = time.monotonic() + wait_seconds
        while time.monotonic() < read_deadline:
            readable, _, _ = select.select([self._fd], [], [], 0.15)
            if not readable:
                continue
            try:
                chunk = os.read(self._fd, 1024)
            except OSError:
                continue
            if not chunk:
                continue
            self._received.extend(chunk)

            # 解析所有已就绪行，找到匹配 id 的 ACK 就停
            while b"\n" in self._received:
                line, _, remainder = self._received.partition(b"\n")
                self._received = bytearray(remainder)
                try:
                    candidate = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if msg_id is not None and candidate.get("id") == msg_id:
                    ack = candidate
                    break
            if ack is not None:
                break

        return {
            "ok": ack is not None and bool(ack.get("ok", True)),
            "bytes": total_written,
            "ack": ack,
            "port": self.path,
        }

    def write_message(self, message: dict[str, Any]) -> int:
        """只写一条 JSON-Lines 消息，不等待 ACK。返回写入字节数。"""
        if self._fd is None:
            raise RuntimeError("SerialSession 未打开")
        encoded = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(encoded) > MAX_SERIAL_LINE_BYTES:
            raise ValueError("发送内容过长，超过串口单包限制")
        view = memoryview(encoded)
        total_written = 0
        write_deadline = time.monotonic() + 2.0
        while total_written < len(encoded):
            if time.monotonic() >= write_deadline:
                raise TimeoutError("串口写入超时")
            _, writable, _ = select.select([], [self._fd], [], 0.2)
            if not writable:
                continue
            total_written += os.write(self._fd, view[total_written:])
        return total_written

    def receive_message(self, wait_seconds: float = 10.0) -> Optional[dict[str, Any]]:
        """读取一条完整的 JSON-Lines 消息（用于接收设备主动上行的数据）。"""
        if self._fd is None:
            raise RuntimeError("SerialSession 未打开")
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            readable, _, _ = select.select([self._fd], [], [], 0.15)
            if not readable:
                continue
            try:
                chunk = os.read(self._fd, 1024)
            except OSError:
                continue
            if not chunk:
                continue
            self._received.extend(chunk)
            while b"\n" in self._received:
                line, _, remainder = self._received.partition(b"\n")
                self._received = bytearray(remainder)
                try:
                    candidate = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                return candidate
        return None

    def send_batch(
        self,
        messages: list[dict[str, Any]],
        wait_seconds: float = 1.5,
    ) -> list[dict[str, Any]]:
        """批量发送多条消息，返回对应结果列表。"""
        results = []
        for message in messages:
            results.append(self.send_message(message, wait_seconds=wait_seconds))
        return results


def serial_batch_exchange(
    path: str,
    baudrate: int,
    messages: list[dict[str, Any]],
    wait_seconds: float = 1.5,
) -> list[dict[str, Any]]:
    """便捷函数：打开串口 -> 批量发送 -> 关闭。返回结果列表。"""
    with SerialSession(path, baudrate) as session:
        return session.send_batch(messages, wait_seconds=wait_seconds)


def build_wav_pcm(pcm: bytes, sample_rate: int = 16000, channels: int = 1, sample_width: int = 2) -> bytes:
    """用原始 PCM 数据构造一个带 44 字节 RIFF/WAVE 头的 WAV 文件。"""
    byte_rate = sample_rate * channels * sample_width
    block_align = channels * sample_width
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(pcm),
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        sample_width * 8,
        b"data",
        len(pcm),
    )
    return header + pcm


def device_message(message_type: str, **values: Any) -> dict[str, Any]:
    result = {
        "type": message_type,
        "id": uuid.uuid4().hex[:12],
        "sent_at": utc_timestamp(),
    }
    result.update(values)
    return result


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "K230AgentConsole/1.0"

    def log_message(self, format_string: str, *args: Any) -> None:
        sys.stdout.write("[console] " + (format_string % args) + "\n")

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("无效的 Content-Length") from exc
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("请求正文为空或过大")
        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("请求正文必须是 JSON 对象")
        return parsed

    def serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in ("", "/") else request_path.lstrip("/")
        target = (STATIC_ROOT / relative).resolve()
        if STATIC_ROOT not in target.parents and target != STATIC_ROOT:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        body = target.read_bytes()
        mime_type, _ = mimetypes.guess_type(target.name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", (mime_type or "application/octet-stream") + ("; charset=utf-8" if target.suffix in (".html", ".css", ".js") else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/api/status":
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "server_url": DEFAULT_LLM_URL,
                    "serial_ports": serial_candidates(),
                    "time": utc_timestamp(),
                },
            )
            return
        if path == "/api/serial/ports":
            self.send_json(HTTPStatus.OK, {"ports": serial_candidates()})
            return
        if path == "/api/v1/system/status":
            self.handle_v1_system_status()
            return
        if path == "/api/v1/models/providers":
            self.handle_v1_models_providers()
            return
        if path == "/api/v1/turns":
            self.send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": {"code": "INVALID_METHOD", "message": "请使用 POST /api/v1/turns 创建任务"}})
            return

        if path.startswith("/api/v1/turns/"):
            suffix = path[len("/api/v1/turns/"):]
            if suffix.endswith("/events"):
                turn_id = suffix[: -len("/events")]
                if not turn_id:
                    self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "TURN_NOT_FOUND", "message": "turn_id 不能为空"}})
                    return
                self.handle_v1_turn_events(turn_id)
                return
            if "/" not in suffix and suffix:
                self.handle_v1_turns_get(suffix)
                return

            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "TURN_NOT_FOUND", "message": "未知 Turn 路径"}})
            return

        self.serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            payload = self.read_json()
            if path == "/api/health":
                self.handle_health(payload)
            elif path == "/api/v1/system/status":
                self.handle_v1_system_status()
            elif path == "/api/v1/models/providers":
                self.handle_v1_models_providers()
            elif path == "/api/v1/models/check":
                self.handle_v1_models_check(payload)
            elif path == "/api/serial/test":
                self.handle_serial_test(payload)
            elif path == "/api/serial/send":
                self.handle_serial_send(payload)
            elif path == "/api/voice/ask":
                self.handle_voice_ask(payload)
            elif path == "/api/voice/listen":
                self.handle_voice_listen(payload)
            elif path == "/api/generate":
                self.handle_generate(payload)
            elif path == "/api/v1/turns":
                self.handle_v1_turns_create(payload)
            elif path.startswith("/api/v1/turns/") and path.endswith("/cancel"):
                turn_id = path[len("/api/v1/turns/") : -len("/cancel")].strip("/")
                if not turn_id:
                    self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": {"code": "INVALID_REQUEST", "message": "turn_id 不能为空"}})
                    return
                self.handle_v1_turns_cancel(turn_id)
            else:
                self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "接口不存在"})
        except (ValueError, json.JSONDecodeError) as exc:
            self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except Exception as exc:  # Deliberately converted into a local API error.
            self.send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})

    def _v1_error(self, exc: Exception, default_status: HTTPStatus = HTTPStatus.BAD_GATEWAY) -> None:
        if isinstance(exc, AppError):
            status = HTTPStatus(exc.status_code) if isinstance(exc.status_code, int) else default_status
            self.send_json(
                status,
                {
                    "ok": False,
                    "error": {
                        "code": exc.code,
                        "message": exc.message,
                        "retryable": bool(exc.retryable),
                        "details": dict(exc.details or {}),
                    },
                },
            )
            return
        if isinstance(exc, ValueError):
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": {"code": "INVALID_REQUEST", "message": str(exc)}},
            )
            return
        self.send_json(default_status, {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}})

    def _send_sse(self, event_type: str, payload: Any) -> None:
        data = json.dumps(payload, ensure_ascii=False)
        frame = f"event: {event_type}\n"
        for line in data.splitlines() or ["{}"]:
            frame += f"data: {line}\n"
        frame += "\n"
        self.wfile.write(frame.encode("utf-8"))
        self.wfile.flush()

    def _current_provider_id(self, server_url: str) -> str:
        return _derive_provider_id(server_url)

    def _current_provider_kind(self, server_url: str) -> str:
        normalized = normalize_base_url(server_url)
        if normalized == GPU2_LLM_URL:
            return "gpu2"
        if normalized.startswith(OPENAI_LLM_URL):
            return "openai_compatible"
        return "http"

    def handle_v1_turns_create(self, payload: dict[str, Any]) -> None:
        try:
            task = _build_turn_payload(payload)
            turn_id = task["turn_id"]
            provider_id = task["provider_id"]

            # provider_id 校验（保持与 providers 列表一致）
            if provider_id not in {item["id"] for item in MODEL_GATEWAY.list_providers()}:
                raise ValueError(f"不支持的 provider_id：{provider_id}")

            _start_turn(task)
            state = _turn_snapshot(turn_id)
            if not state:
                raise RuntimeError("任务已创建但未进入运行态")

            self.send_json(
                HTTPStatus.ACCEPTED,
                {
                    "ok": True,
                    "turn_id": turn_id,
                    "status": state.get("status", TURN_STATUS_ACCEPTED),
                    "events_url": f"/api/v1/turns/{turn_id}/events",
                },
            )
        except AppError as exc:
            self._v1_error(exc, default_status=HTTPStatus.UNAUTHORIZED if exc.code == "MODEL_AUTH_FAILED" else HTTPStatus.BAD_REQUEST)
        except RuntimeError as exc:
            self._v1_error(AppError("MODEL_AUTH_FAILED", str(exc), status_code=401, retryable=False), default_status=HTTPStatus.UNAUTHORIZED)
        except ValueError as exc:
            self._v1_error(ValueError(str(exc)), default_status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # pragma: no cover - defensive
            self._v1_error(exc, default_status=HTTPStatus.BAD_GATEWAY)

    def handle_v1_turns_get(self, turn_id: str) -> None:
        state = _turn_snapshot(turn_id)
        if not state:
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "TURN_NOT_FOUND", "message": "任务不存在或已过期"}})
            return

        state.setdefault("events_url", f"/api/v1/turns/{turn_id}/events")
        self.send_json(HTTPStatus.OK, state)

    def handle_v1_turns_cancel(self, turn_id: str) -> None:
        state = _turn_snapshot(turn_id)
        if not state:
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "TURN_NOT_FOUND", "message": "任务不存在或已过期"}})
            return

        if state.get("status") in TURN_TERMINAL_STATUSES:
            self.send_json(HTTPStatus.OK, state)
            return

        event = TURN_CANCEL_EVENTS.get(turn_id)
        if event is not None:
            event.set()

        _set_turn_status(
            turn_id,
            TURN_STATUS_CANCELLED,
            error={
                "code": "TURN_CANCELLED",
                "message": "用户手动取消",
                "retryable": False,
                "details": {},
            },
        )
        _append_turn_event(turn_id, "turn.cancelled", {"reason": "用户取消"})
        state = _turn_snapshot(turn_id)
        if state is None:
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "TURN_NOT_FOUND", "message": "任务不存在或已过期"}})
            return
        state.setdefault("events_url", f"/api/v1/turns/{turn_id}/events")
        self.send_json(HTTPStatus.OK, state)

    def handle_v1_turn_events(self, turn_id: str) -> None:
        state = _turn_snapshot(turn_id)
        if not state:
            self.send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "TURN_NOT_FOUND", "message": "任务不存在或已过期"}})
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        emitted = 0
        last_snapshot = state
        expiry = time.monotonic() + 120.0
        try:
            while True:
                for event in last_snapshot.get("events", [])[emitted:]:
                    self._send_sse("turn.event", event)
                    emitted += 1

                status = last_snapshot.get("status", "")
                if status in TURN_TERMINAL_STATUSES:
                    self._send_sse("turn.status", {"turn_id": turn_id, "status": status})
                    if time.monotonic() >= expiry:
                        break
                    time.sleep(0.25)
                else:
                    self._send_sse("turn.status", {"turn_id": turn_id, "status": status})

                if time.monotonic() >= expiry:
                    break

                time.sleep(0.5)
                refreshed = _turn_snapshot(turn_id)
                if refreshed is None:
                    break
                last_snapshot = refreshed
        except BrokenPipeError:
            return
        except Exception:
            return

    def handle_v1_system_status(self) -> None:
        providers = MODEL_GATEWAY.list_providers()
        current_provider_id = self._current_provider_id(DEFAULT_LLM_URL)
        selected_provider = next((item for item in providers if item.get("id") == current_provider_id), None)
        self.send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "version": "2.0.0",
                "server_time": utc_timestamp(),
                "model_gateway": {
                    "configured": True,
                    "provider_id": current_provider_id,
                    "provider": self._current_provider_kind(DEFAULT_LLM_URL),
                    "provider_name": selected_provider.get("display_name") if selected_provider else None,
                },
                "device_gateway": {
                    "connected": False,
                    "device_id": None,
                },
            },
        )

    def handle_v1_models_providers(self) -> None:
        self.send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "providers": MODEL_GATEWAY.list_providers(),
                "selected_provider_id": self._current_provider_id(DEFAULT_LLM_URL),
            },
        )

    def handle_v1_models_check(self, payload: dict[str, Any]) -> None:
        try:
            provider_id = str(payload.get("provider_id", "")).strip()
            if not provider_id:
                raise ValueError("provider_id 不能为空")

            if provider_id == "openai-default":
                openai_api_key = resolve_openai_api_key(payload)
                openai_model = resolve_openai_model(payload, OPENAI_DEFAULT_MODEL)
                provider = MODEL_GATEWAY.resolve_provider_by_id(
                    provider_id,
                    model_name=openai_model,
                    api_key=openai_api_key,
                )
            else:
                provider = MODEL_GATEWAY.resolve_provider_by_id(provider_id)

            started = time.time()
            result = provider.health()
            latency_ms = int((time.time() - started) * 1000)
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "provider_id": provider_id,
                    "provider": provider.kind,
                    "model": result.get("model"),
                    "status": result.get("status", "error"),
                    "model_loaded": bool(result.get("model_loaded", False)),
                    "latency_ms": latency_ms,
                },
            )
        except RuntimeError as exc:
            self._v1_error(AppError("MODEL_AUTH_FAILED", str(exc), status_code=401, retryable=False), default_status=HTTPStatus.UNAUTHORIZED)
        except Exception as exc:  # keep v1 error contract, avoid legacy v1 fallback behavior.
            self._v1_error(exc, default_status=HTTPStatus.BAD_GATEWAY)

    def handle_health(self, payload: dict[str, Any]) -> None:
        base_url = normalize_base_url(payload.get("server_url"))
        if base_url == GPU2_LLM_URL:
            result = MODEL_GATEWAY.health(
                server_url=base_url,
                openai_api_key=OPENAI_API_KEY,
            )
            status = 200
        elif base_url.startswith(OPENAI_LLM_URL):
            _, openai_model = parse_openai_spec(base_url)
            openai_model = resolve_openai_model(payload, openai_model)
            openai_api_key = resolve_openai_api_key(payload)
            result = MODEL_GATEWAY.health(
                server_url=base_url,
                openai_model=openai_model,
                openai_api_key=openai_api_key,
            )
            status = 200
        else:
            status, result = request_json(base_url + "/health", timeout=8.0)
            if not isinstance(result, dict):
                raise RuntimeError("模型服务返回非 JSON")
        ok = status == 200 and result.get("status") == "ok" and bool(result.get("model_loaded"))
        self.send_json(
            HTTPStatus.OK if ok else HTTPStatus.BAD_GATEWAY,
            {"ok": ok, "status_code": status, "health": result, "server_url": base_url},
        )

    def handle_serial_test(self, payload: dict[str, Any]) -> None:
        message = device_message("ping")
        result = serial_exchange(
            serial_payload_port(payload),
            serial_payload_baudrate(payload),
            message,
        )
        self.send_json(HTTPStatus.OK if result["ok"] else HTTPStatus.BAD_GATEWAY, {"ok": result["ok"], "delivery": result})

    def handle_serial_send(self, payload: dict[str, Any]) -> None:
        text = str(payload.get("text", "")).strip()
        if not text:
            raise ValueError("发送文字不能为空")
        message = device_message("assistant", text=text)
        result = serial_exchange(
            serial_payload_port(payload),
            serial_payload_baudrate(payload),
            message,
        )
        self.send_json(HTTPStatus.OK if result["ok"] else HTTPStatus.BAD_GATEWAY, {"ok": result["ok"], "delivery": result})

    def _receive_audio(self, session: Any, timeout_seconds: float):
        """从串口接收 audio_meta/audio_chunk*/audio_end，返回 (meta, pcm_bytes)。"""
        meta = None
        chunks = {}
        total_chunks = None
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            msg = session.receive_message(wait_seconds=1.0)
            if msg is None:
                continue
            mtype = str(msg.get("type", ""))
            if mtype == "audio_meta":
                meta = msg
                total_chunks = int(msg.get("total_chunks", 0))
            elif mtype == "audio_chunk":
                seq = int(msg.get("seq", 0))
                chunks[seq] = msg.get("data", "")
            elif mtype == "audio_end":
                break
        if meta is None:
            raise RuntimeError("未收到音频元数据")
        if total_chunks is None or len(chunks) < total_chunks:
            raise RuntimeError("音频分块不完整：%d/%d" % (len(chunks), total_chunks or 0))
        b64 = "".join(chunks[i] for i in range(total_chunks))
        pcm = base64.b64decode(b64)
        return meta, pcm

    def _voice_process(self, serial_port: str, baudrate: int, meta: dict[str, Any], pcm: bytes, instruction: str) -> dict[str, Any]:
        """构造 WAV -> 送 omni 模型 -> 下发 assistant，返回响应体。"""
        sample_rate = int(meta.get("sample_rate", 16000))
        channels = int(meta.get("channels", 1))
        sample_width = int(meta.get("sample_width", 2))
        wav_bytes = build_wav_pcm(pcm, sample_rate, channels, sample_width)
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")

        provider = MODEL_GATEWAY.resolve_provider_by_id("gpu2-default")
        result = provider.generate_audio(audio_b64, instruction)
        answer = result.text

        delivery = None
        try:
            with SerialSession(serial_port, baudrate) as session:
                delivery = session.send_message(
                    device_message("assistant", text=answer, state="speaking", expression="focused"),
                    wait_seconds=2.0,
                )
        except Exception as exc:
            delivery = {"ok": False, "error": str(exc)}

        return {
            "ok": True,
            "text": answer,
            "elapsed_ms": result.latency_ms,
            "server_url": DEFAULT_LLM_URL,
            "delivery": delivery,
            "audio_bytes": len(pcm),
        }

    def handle_voice_ask(self, payload: dict[str, Any]) -> None:
        """命令触发：下发录音指令 -> 收音频 -> 送 omni 模型 -> 文字回屏。"""
        serial_port = serial_payload_port(payload)
        if not serial_port:
            raise ValueError("请先选择串口")
        baudrate = serial_payload_baudrate(payload)
        try:
            duration_s = float(payload.get("duration_s", 4.0))
        except (TypeError, ValueError):
            duration_s = 4.0
        duration_s = min(max(duration_s, 1.0), 15.0)
        instruction = str(payload.get("instruction", "")).strip() or "请转写这段语音，并直接回答其中的问题。"

        with SerialSession(serial_port, baudrate) as session:
            session.write_message(device_message("record", duration_s=duration_s))
            meta, pcm = self._receive_audio(session, duration_s + 30.0)

        self.send_json(HTTPStatus.OK, self._voice_process(serial_port, baudrate, meta, pcm, instruction))

    def handle_voice_listen(self, payload: dict[str, Any]) -> None:
        """按键触发：等待 K1 录音上传（最长 listen_seconds）-> 送模型 -> 回屏。"""
        serial_port = serial_payload_port(payload)
        if not serial_port:
            raise ValueError("请先选择串口")
        baudrate = serial_payload_baudrate(payload)
        try:
            listen_seconds = float(payload.get("listen_seconds", 40.0))
        except (TypeError, ValueError):
            listen_seconds = 40.0
        listen_seconds = min(max(listen_seconds, 5.0), 120.0)
        instruction = str(payload.get("instruction", "")).strip() or "请转写这段语音，并直接回答其中的问题。"

        with SerialSession(serial_port, baudrate) as session:
            meta, pcm = self._receive_audio(session, listen_seconds)

        self.send_json(HTTPStatus.OK, self._voice_process(serial_port, baudrate, meta, pcm, instruction))

    def handle_generate(self, payload: dict[str, Any]) -> None:
        generate_payload = _build_generate_turn_payload(payload)
        if str(payload.get("openai_api_key", "")).strip():
            generate_payload["openai_api_key"] = str(payload.get("openai_api_key")).strip()
        if str(payload.get("openai_model", "")).strip():
            generate_payload["openai_model"] = str(payload.get("openai_model")).strip()
        if payload.get("model"):
            generate_payload["openai_model"] = str(payload.get("model")).strip()

        task = _build_turn_payload(generate_payload)
        if task["provider_id"] not in {item["id"] for item in MODEL_GATEWAY.list_providers()}:
            raise ValueError(f"不支持的 provider_id：{task['provider_id']}")

        turn_id = _start_turn(task)
        final_state = _wait_turn_sync(turn_id)
        if final_state.get("status") == TURN_STATUS_FAILED:
            raise RuntimeError(final_state.get("error", {}).get("message", "任务处理失败"))
        if final_state.get("status") == TURN_STATUS_CANCELLED:
            raise RuntimeError("任务已取消")

        answer = str(final_state.get("answer", "")).strip()
        answer = re.sub(r"^\s*<think>.*?</think>\s*", "", answer, flags=re.DOTALL).strip()
        for role_label in ("Assistant：", "Assistant:", "助手：", "助手:"):
            answer = answer.replace("\n\n" + role_label, "\n\n")
            answer = answer.replace("\n" + role_label, "\n")
            if answer.startswith(role_label):
                answer = answer[len(role_label):].lstrip()
        if not answer:
            raise RuntimeError("模型接口未返回 text")

        send_to_device = bool(final_state.get("device", {}).get("send_to_device"))
        delivery = final_state.get("device_delivery") if send_to_device else None
        if send_to_device and delivery is None:
            delivery = {"ok": False, "error": "设备交付状态缺失"}
        thinking_delivery = final_state.get("thinking_delivery")
        self.send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "text": answer,
                "used_prompt": final_state.get("prompt", ""),
                "elapsed_ms": final_state.get("total_ms") or 0,
                "server_url": generate_payload.get("server_url", DEFAULT_LLM_URL),
                "delivery": delivery,
                "thinking_delivery": thinking_delivery,
                "turn_id": turn_id,
            },
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="K230 Agent Console local controller")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--open", action="store_true", dest="open_browser")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    server = ThreadingHTTPServer((args.host, args.port), ConsoleHandler)
    url = "http://{}:{}/".format(args.host, args.port)
    print("K230 Agent Console:", url)
    print("LLM endpoint:", DEFAULT_LLM_URL)
    if args.open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nK230 Agent Console stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
