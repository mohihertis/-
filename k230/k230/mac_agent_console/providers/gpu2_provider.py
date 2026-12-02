#!/usr/bin/env python3
"""GPU2 provider wrapper around existing SSH+helper flow."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess

from ..config import DEFAULT_GPU2_LLM_URL, DEFAULT_GPU2_SSH_HOST
from ..errors import AppError
from .base import ModelGenerationRequest, ModelGenerationResult, ModelProvider, sanitize_text_for_device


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
        data=json.dumps(body).encode("utf-8"),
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
elif config["action"] == "audio_generate":
    body = {
        "model": config["model"],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": config["text"]},
                    {
                        "type": "audio_url",
                        "audio_url": {"url": "data:audio/wav;base64," + config["audio_base64"]},
                    },
                ],
            }
        ],
        "max_tokens": config["max_new_tokens"],
        "temperature": 0.3,
        "modalities": ["text"],
    }
    headers["Content-Type"] = "application/json"
    api_request = request.Request(
        "http://127.0.0.1:8099/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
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
        "model": result.get("model", config["model"]),
    }, ensure_ascii=False))
else:
    raise ValueError("Unsupported GPU2 action")
'''


class GPU2Provider(ModelProvider):
    """调用现有 SSH 方式访问 GPU2 推理服务。"""

    def __init__(self, ssh_host: str = DEFAULT_GPU2_SSH_HOST) -> None:
        super().__init__(provider_id="gpu2-default", kind="gpu2", model="")
        self.ssh_host = ssh_host
        self.model = os.environ.get("K230_GPU2_MODEL", "")

    def _run_helper(self, action: str, prompt: str, max_new_tokens: int) -> dict:
        remote_command = "python3 -c " + shlex.quote(GPU2_REMOTE_HELPER)
        completed = subprocess.run(
            ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", self.ssh_host, remote_command],
            input=json.dumps(
                {"action": action, "prompt": prompt, "max_new_tokens": max_new_tokens, "model": self.model},
                ensure_ascii=False,
            ),
            text=True,
            capture_output=True,
            timeout=200.0,
            check=False,
        )
        if completed.returncode != 0:
            detail = completed.stderr.strip() or "SSH request failed"
            raise AppError("MODEL_UNAVAILABLE", "GPU2 模型请求失败：" + detail[-800:])
        try:
            parsed = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise AppError("MODEL_BAD_RESPONSE", "GPU2 返回非 JSON") from exc
        if not isinstance(parsed, dict):
            raise AppError("MODEL_BAD_RESPONSE", "GPU2 返回格式错误")
        return parsed

    def health(self) -> dict:
        result = self._run_helper("health", "", 0)
        status = "ok" if bool(result.get("status") == "ok" and result.get("model_loaded")) else "error"
        return {
            "status": status,
            "model_loaded": bool(result.get("model_loaded", False)),
            "model": result.get("model", self.model),
            "provider": "GPU2 vLLM-Omni",
            "raw": result,
        }

    def generate(self, request: ModelGenerationRequest) -> ModelGenerationResult:
        started = self._now_ms()
        result = self._run_helper("generate", request.prompt, request.max_new_tokens)
        latency = self._measure_ms(started, self._now_ms())
        text = result.get("text")
        if not isinstance(text, str):
            raise AppError("MODEL_BAD_RESPONSE", "GPU2 返回缺少文本")
        return ModelGenerationResult(
            text=sanitize_text_for_device(text),
            model=str(result.get("model", self.model) or self.model),
            provider=self.kind,
            used_prompt=str(result.get("used_prompt", request.prompt)),
            latency_ms=latency,
            raw=result,
        )

    def generate_audio(self, audio_base64: str, text: str, max_new_tokens: int = 512) -> ModelGenerationResult:
        """把 WAV base64 音频发给 omni 模型，返回转写后的文本回答。"""
        started = self._now_ms()
        remote_command = "python3 -c " + shlex.quote(GPU2_REMOTE_HELPER)
        completed = subprocess.run(
            ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", self.ssh_host, remote_command],
            input=json.dumps(
                {
                    "action": "audio_generate",
                    "text": text,
                    "audio_base64": audio_base64,
                    "max_new_tokens": max_new_tokens,
                    "model": self.model,
                },
                ensure_ascii=False,
            ),
            text=True,
            capture_output=True,
            timeout=200.0,
            check=False,
        )
        if completed.returncode != 0:
            detail = completed.stderr.strip() or "SSH request failed"
            raise AppError("MODEL_UNAVAILABLE", "GPU2 模型请求失败：" + detail[-800:])
        try:
            parsed = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise AppError("MODEL_BAD_RESPONSE", "GPU2 返回非 JSON") from exc
        if not isinstance(parsed, dict):
            raise AppError("MODEL_BAD_RESPONSE", "GPU2 返回格式错误")
        text_out = parsed.get("text")
        if not isinstance(text_out, str):
            raise AppError("MODEL_BAD_RESPONSE", "GPU2 返回缺少文本")
        latency = self._measure_ms(started, self._now_ms())
        return ModelGenerationResult(
            text=sanitize_text_for_device(text_out),
            model=str(parsed.get("model", self.model) or self.model),
            provider=self.kind,
            used_prompt=text,
            latency_ms=latency,
            raw=parsed,
        )
