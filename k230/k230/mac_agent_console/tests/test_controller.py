import importlib.util
import json
import os
import pty
import time
import threading
import unittest
from pathlib import Path
from unittest import mock


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"
SPEC = importlib.util.spec_from_file_location("k230_console_server", SERVER_PATH)
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)


class ControllerTests(unittest.TestCase):
    def test_resolve_openai_api_key_prefers_payload(self):
        self.assertEqual(
            server.resolve_openai_api_key({"openai_api_key": "payload-key"}),
            "payload-key",
        )

    def test_resolve_openai_api_key_fallback_to_env(self):
        with mock.patch.object(server, "OPENAI_API_KEY", "env-key"):
            self.assertEqual(server.resolve_openai_api_key({}), "env-key")

    def test_resolve_openai_model_prefers_payload(self):
        self.assertEqual(
            server.resolve_openai_model(
                {"openai_model": "payload-model"},
                "fallback-model",
            ),
            "payload-model",
        )

    def test_resolve_openai_model_fallback(self):
        self.assertEqual(
            server.resolve_openai_model({}, "fallback-model"),
            "fallback-model",
        )

    def test_normalize_server_url(self):
        self.assertEqual(server.normalize_base_url("http://localhost:8000/"), "http://localhost:8000")
        with self.assertRaises(ValueError):
            server.normalize_base_url("localhost:8000")

    def test_parse_openai_spec_keeps_custom_api_path(self):
        base_url, model = server.parse_openai_spec("openai://ark.cn-beijing.volces.com/api/plan/v3?model=deepseek-v3")
        self.assertEqual(base_url, "https://ark.cn-beijing.volces.com/api/plan/v3")
        self.assertEqual(model, "deepseek-v3")

    def test_openai_health_without_model_list_keeps_healthy(self):
        response = mock.Mock()
        response.read.return_value = json.dumps({"object": "list"}, ensure_ascii=False).encode("utf-8")
        response.__enter__ = mock.Mock(return_value=response)
        response.__exit__ = mock.Mock(return_value=False)

        with mock.patch.object(server, "OPENAI_API_KEY", "unit-test-key"):
            with mock.patch.object(server.request, "urlopen", return_value=response):
                result = server.openai_health("https://api.openai.com/v1", "deepseek-v3", "unit-test-key")
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["model_loaded"])

    def test_gpu2_request_returns_sanitized_remote_result(self):
        completed = mock.Mock(
            returncode=0,
            stdout=json.dumps({"text": "GPU2 回答", "model": server.GPU2_MODEL}),
            stderr="",
        )
        with mock.patch.object(server.subprocess, "run", return_value=completed) as run:
            result = server.gpu2_request("generate", prompt="你好", max_new_tokens=32)
        self.assertEqual(result["text"], "GPU2 回答")
        self.assertEqual(
            run.call_args.kwargs["input"],
            json.dumps(
                {"action": "generate", "prompt": "你好", "max_new_tokens": 32, "model": ""},
                ensure_ascii=False,
            ),
        )

    def test_device_message_has_protocol_fields(self):
        message = server.device_message("assistant", text="你好")
        self.assertEqual(message["type"], "assistant")
        self.assertEqual(message["text"], "你好")
        self.assertTrue(message["id"])
        self.assertTrue(message["sent_at"].endswith("Z"))

    def test_usbmodem_is_rejected_to_avoid_ide_conflict(self):
        with self.assertRaisesRegex(ValueError, "CanMV IDE"):
            server.validate_serial_path("/dev/cu.usbmodem0010000001")

    def test_ch342_usbmodem_name_is_accepted(self):
        path = "/dev/cu.usbmodem5B080323033"
        with mock.patch.object(server.os.path, "exists", return_value=True):
            self.assertEqual(server.validate_serial_path(path), path)

    def test_serial_json_line_and_ack(self):
        master_fd, slave_fd = pty.openpty()
        slave_path = os.ttyname(slave_fd)
        message = server.device_message("ping")
        observed = {}

        def responder():
            line = b""
            while b"\n" not in line:
                line += os.read(master_fd, 1024)
            observed.update(json.loads(line.split(b"\n", 1)[0].decode("utf-8")))
            ack = {"type": "pong", "id": observed["id"], "ok": True}
            os.write(master_fd, (json.dumps(ack) + "\n").encode("utf-8"))

        thread = threading.Thread(target=responder, daemon=True)
        thread.start()
        try:
            with mock.patch.object(server, "validate_serial_path", return_value=slave_path):
                result = server.serial_exchange(slave_path, 115200, message)
        finally:
            os.close(master_fd)
            os.close(slave_fd)

        thread.join(timeout=1)
        self.assertEqual(observed["type"], "ping")
        self.assertTrue(result["ok"])
        self.assertEqual(result["ack"]["type"], "pong")

    def test_v1_system_status(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        handler.handle_v1_system_status()

        status = handler.send_json.call_args.args[1]
        self.assertTrue(status["ok"])
        self.assertEqual(status["version"], "2.0.0")
        self.assertIn("model_gateway", status)

    def test_v1_models_providers(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        handler.handle_v1_models_providers()

        payload = handler.send_json.call_args.args[1]
        self.assertTrue(payload["ok"])
        self.assertIn("providers", payload)
        self.assertIn("selected_provider_id", payload)

    def test_v1_models_check_requires_provider_id(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        handler.handle_v1_models_check({})

        response = handler.send_json.call_args.args[1]
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_REQUEST")

    def test_v1_models_check_gpu2_uses_gateway(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()
        mock_provider = mock.Mock()
        mock_provider.kind = "gpu2"
        mock_provider.health.return_value = {
            "status": "ok",
            "model_loaded": True,
            "model": "openbmb/MiniCPM-o-4_5",
        }

        with mock.patch.object(server.MODEL_GATEWAY, "resolve_provider_by_id", return_value=mock_provider) as get_provider:
            handler.handle_v1_models_check({"provider_id": "gpu2-default"})

        get_provider.assert_called_once_with("gpu2-default")
        response = handler.send_json.call_args.args[1]
        self.assertTrue(response["ok"])
        self.assertEqual(response["provider"], "gpu2")
        self.assertEqual(response["model"], "openbmb/MiniCPM-o-4_5")

    def test_v1_models_check_openai_without_key(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        with mock.patch.object(server, "OPENAI_API_KEY", ""):
            handler.handle_v1_models_check({"provider_id": "openai-default"})

        status_code = handler.send_json.call_args.args[0]
        response = handler.send_json.call_args.args[1]
        self.assertEqual(status_code, 401)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "MODEL_AUTH_FAILED")

    def test_v1_turns_create_requires_prompt(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        handler.handle_v1_turns_create({"provider_id": "gpu2-default"})

        status_code = handler.send_json.call_args.args[0]
        response = handler.send_json.call_args.args[1]
        self.assertEqual(status_code, 400)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_REQUEST")

    def test_v1_turns_create_gpu2_accepted_and_get(self):
        create_handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        create_handler.send_json = mock.Mock()

        def execute_fake(task):
            server._set_turn_status(
                task["turn_id"],
                server.TURN_STATUS_COMPLETED,
                answer="mock-answer",
                model="openbmb/MiniCPM-o-4_5",
                model_ms=12,
                total_ms=20,
            )

        with mock.patch.object(server, "_turn_execute", side_effect=execute_fake):
            create_handler.handle_v1_turns_create({"prompt": "你好", "provider_id": "gpu2-default"})

        status_code = create_handler.send_json.call_args.args[0]
        response = create_handler.send_json.call_args.args[1]
        self.assertEqual(status_code, 202)
        self.assertTrue(response["ok"])
        turn_id = response["turn_id"]
        self.assertTrue(turn_id.startswith("turn_"))

        for _ in range(20):
            state = server._turn_snapshot(turn_id)
            if state and state.get("status") == server.TURN_STATUS_COMPLETED:
                break
            time.sleep(0.05)

        get_handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        get_handler.send_json = mock.Mock()
        get_handler.handle_v1_turns_get(turn_id)

        get_status = get_handler.send_json.call_args.args[0]
        get_response = get_handler.send_json.call_args.args[1]
        self.assertEqual(get_status, 200)
        self.assertEqual(get_response["turn_id"], turn_id)
        self.assertIn("events", get_response)

    def test_v1_turns_cancel(self):
        create_handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        create_handler.send_json = mock.Mock()

        with mock.patch.object(server, "_turn_execute", side_effect=lambda task: None):
            create_handler.handle_v1_turns_create({"prompt": "你是谁", "provider_id": "gpu2-default"})

        turn_id = create_handler.send_json.call_args.args[1]["turn_id"]

        cancel_handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        cancel_handler.send_json = mock.Mock()
        cancel_handler.handle_v1_turns_cancel(turn_id)

        cancel_status = cancel_handler.send_json.call_args.args[0]
        cancel_response = cancel_handler.send_json.call_args.args[1]
        self.assertEqual(cancel_status, 200)
        self.assertEqual(cancel_response["status"], server.TURN_STATUS_CANCELLED)

    def test_v1_turns_create_openai_without_key(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        with mock.patch.object(server, "OPENAI_API_KEY", ""):
            handler.handle_v1_turns_create({"prompt": "hello", "provider_id": "openai-default"})

        status_code = handler.send_json.call_args.args[0]
        response = handler.send_json.call_args.args[1]
        self.assertEqual(status_code, 401)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "MODEL_AUTH_FAILED")

    def test_v1_turns_get_not_found(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()
        handler.handle_v1_turns_get("missing-turn-id")

        status_code = handler.send_json.call_args.args[0]
        response = handler.send_json.call_args.args[1]
        self.assertEqual(status_code, 404)
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "TURN_NOT_FOUND")

    def test_handle_generate_success_from_turn(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        final_state = {
            "status": "completed",
            "answer": "模型回复",
            "total_ms": 120,
            "prompt": "任务：作为运行在K230智能展示窗口中的AI伙伴回答用户。回答会同时显示在Mac控制窗口和K230的640x480小屏幕。\n"
            "规则：只输出最终中文答案；内容简洁自然；不要复述任务或规则；不要输出Assistant、User、助手等角色标签；不要质疑或否认K230设备与当前场景。\n"
            "用户问题：你好\n"
            "最终答案：",
            "device_delivery": {
                "requested": False,
                "delivered": False,
            },
            "thinking_delivery": None,
            "device": {
                "send_to_device": False,
            },
        }

        with mock.patch.object(server, "_start_turn", return_value="turn_test") as mocked_start_turn:
            with mock.patch.object(server, "_wait_turn_sync", return_value=final_state):
                handler.handle_generate({"prompt": "你好"})

        status_code = handler.send_json.call_args.args[0]
        response = handler.send_json.call_args.args[1]
        self.assertEqual(status_code, 200)
        self.assertTrue(response["ok"])
        self.assertEqual(response["text"], "模型回复")
        self.assertEqual(response["turn_id"], "turn_test")
        mocked_start_turn.assert_called_once()

    def test_handle_generate_failed_from_turn(self):
        handler = server.ConsoleHandler.__new__(server.ConsoleHandler)
        handler.send_json = mock.Mock()

        with mock.patch.object(server, "_start_turn", return_value="turn_fail"):
            with mock.patch.object(
                server,
                "_wait_turn_sync",
                return_value={"status": "failed", "error": {"message": "模型失败"}},
            ):
                with self.assertRaises(RuntimeError):
                    handler.handle_generate({"prompt": "你好"})


if __name__ == "__main__":
    unittest.main()
