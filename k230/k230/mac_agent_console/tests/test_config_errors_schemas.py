import os
import unittest

from mac_agent_console import config, errors, schemas


class ConfigTests(unittest.TestCase):
    def test_load_config_defaults(self):
        cfg = config.AppConfig.load({})
        self.assertEqual(cfg.llm_base_url, config.DEFAULT_GPU2_LLM_URL)
        self.assertEqual(cfg.gpu2_ssh_host, config.DEFAULT_GPU2_SSH_HOST)
        self.assertEqual(cfg.openai_base_url, config.DEFAULT_OPENAI_BASE_URL)
        self.assertEqual(cfg.openai_default_model, config.DEFAULT_OPENAI_MODEL)
        self.assertEqual(cfg.host, config.DEFAULT_HOST)
        self.assertEqual(cfg.port, config.DEFAULT_PORT)

    def test_load_config_env_override(self):
        env = {
            "K230_LLM_BASE_URL": "openai://example.com/v1?model=gpt-4o-mini",
            "K230_GPU2_SSH_HOST": "192.168.0.9",
            "K230_OPENAI_API_KEY": "k230-key",
            "OPENAI_API_KEY": "fallback-key",
            "K230_OPENAI_BASE_URL": "https://api.openai.test/v1",
            "K230_OPENAI_MODEL": "mini",
            "K230_AGENT_HOST": "0.0.0.0",
            "K230_AGENT_PORT": "9001",
        }
        cfg = config.AppConfig.load(env)
        self.assertEqual(cfg.llm_base_url, "openai://example.com/v1?model=gpt-4o-mini")
        self.assertEqual(cfg.gpu2_ssh_host, "192.168.0.9")
        self.assertEqual(cfg.openai_fallback_api_key, "k230-key")
        self.assertEqual(cfg.openai_base_url, "https://api.openai.test/v1")
        self.assertEqual(cfg.openai_default_model, "mini")
        self.assertEqual(cfg.host, "0.0.0.0")
        self.assertEqual(cfg.port, 9001)
        self.assertTrue(cfg.has_openai_api_key)

    def test_openai_key_fallback_order(self):
        cfg = config.AppConfig.load(
            {
                "K230_OPENAI_API_KEY": "primary",
                "OPENAI_API_KEY": "fallback",
            }
        )
        self.assertEqual(cfg.effective_openai_api_key, "primary")

        cfg2 = config.AppConfig.load({"OPENAI_API_KEY": "only-fallback"})
        self.assertEqual(cfg2.effective_openai_api_key, "only-fallback")

        cfg3 = config.AppConfig.load({})
        self.assertEqual(cfg3.effective_openai_api_key, "")


class ErrorTests(unittest.TestCase):
    def test_app_error_struct(self):
        err = errors.AppError(
            code="INVALID_REQUEST",
            message="缺少参数",
            retryable=False,
            details={"field": "server_url"},
            status_code=400,
        )
        payload = err.to_dict()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "INVALID_REQUEST")
        self.assertFalse(payload["error"]["retryable"])
        self.assertEqual(payload["error"]["details"]["field"], "server_url")

    def test_error_with_details_merge(self):
        err = errors.AppError("MODEL_TIMEOUT", "timeout", retryable=True, details={"attempts": 1})
        next_error = err.with_details(attempts=2, route="/api/v1/models/check")
        self.assertEqual(next_error.code, err.code)
        self.assertEqual(next_error.details["attempts"], 2)
        self.assertEqual(next_error.details["route"], "/api/v1/models/check")
        self.assertTrue(errors.is_retryable(next_error))


class SchemaTests(unittest.TestCase):
    def test_parse_generate_payload(self):
        payload = schemas.parse_generate_payload(
            {
                "server_url": "gpu2://minicpm-o-4.5",
                "prompt": "Hello",
                "serial_port": "/dev/cu.test",
                "baudrate": "115200",
                "max_new_tokens": "256",
                "openai_api_key": "k",
                "openai_model": "gpt-4o-mini",
            }
        )
        self.assertEqual(payload.server_url, "gpu2://minicpm-o-4.5")
        self.assertEqual(payload.prompt, "Hello")
        self.assertEqual(payload.baudrate, 115200)
        self.assertEqual(payload.max_new_tokens, 256)

    def test_parse_serial_payload_missing_port(self):
        with self.assertRaises(errors.AppError) as ctx:
            schemas.parse_serial_payload({})
        self.assertEqual(ctx.exception.code, "INVALID_REQUEST")

    def test_parse_json_invalid(self):
        with self.assertRaises(errors.AppError):
            schemas.parse_json("{invalid-json")

    def test_redact_sensitive(self):
        text = schemas.redact_sensitive({"api_key": "abcdef", "name": "ok", "authorization": "token123"})
        self.assertEqual(text["name"], "ok")
        self.assertIn("**", text["api_key"])
        self.assertIn("**", text["authorization"])

    def test_sanitize_value_short(self):
        self.assertEqual(schemas.sanitize_value("abc", keep_prefix=2, keep_suffix=2), "***")

    def test_parse_json_text(self):
        body = schemas.parse_json('{\"x\":1}')
        self.assertEqual(body["x"], 1)


if __name__ == "__main__":
    unittest.main()
