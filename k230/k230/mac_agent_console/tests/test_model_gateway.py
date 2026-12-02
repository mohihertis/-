import json
import unittest
from unittest import mock
from urllib import error

from mac_agent_console.core.model_gateway import ModelGateway
from mac_agent_console.providers.base import ModelGenerationRequest, ModelGenerationResult
from mac_agent_console.errors import AppError
from mac_agent_console.config import (
    DEFAULT_GPU2_LLM_URL,
    DEFAULT_OPENAI_BASE_URL,
    DEFAULT_OPENAI_MODEL,
)


class FakeProvider:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def health(self):
        if self.error:
            raise self.error
        return {"status": "ok", "model_loaded": True, "model": "fake"}

    def generate(self, request):
        if self.error:
            raise self.error
        return self.result


class ModelGatewayTests(unittest.TestCase):
    def test_resolve_gpu2_provider(self):
        gateway = ModelGateway()
        provider = gateway.resolve_provider(DEFAULT_GPU2_LLM_URL)
        self.assertEqual(provider.kind, "gpu2")

    def test_resolve_openai_provider_and_custom_path(self):
        provider = ModelGateway().resolve_provider(
            "openai://ark.cn-beijing.volces.com/api/plan/v3?model=deepseek-v3",
            model_name="ignored",
            api_key="k",
        )
        self.assertEqual(provider.kind, "openai_compatible")
        self.assertIn("/api/plan/v3", provider.config.base_url)
        self.assertEqual(provider.config.model, "deepseek-v3")

    def test_resolve_provider_by_id_openai_default(self):
        provider = ModelGateway().resolve_provider_by_id(
            "openai-default",
            api_key="unit-key",
        )
        self.assertEqual(provider.kind, "openai_compatible")
        self.assertEqual(provider.config.base_url, DEFAULT_OPENAI_BASE_URL)
        self.assertEqual(provider.config.model, DEFAULT_OPENAI_MODEL)

    def test_resolve_provider_by_id_unknown(self):
        with self.assertRaises(AppError) as ctx:
            ModelGateway().resolve_provider_by_id("missing-provider", api_key="k")
        self.assertEqual(ctx.exception.code, "INVALID_REQUEST")

    def test_model_gateway_health_raises_auth_error(self):
        gateway = ModelGateway()
        with mock.patch.object(
            gateway,
            "resolve_provider",
            return_value=FakeProvider(error=AppError("MODEL_AUTH_FAILED", "认证失败")),
        ):
            with self.assertRaises(AppError) as ctx:
                gateway.health("gpu2://minicpm-o-4.5")
            self.assertEqual(ctx.exception.code, "MODEL_AUTH_FAILED")

    def test_generate_returns_model_result(self):
        fake_result = ModelGenerationResult(
            text="你好",
            model="fake",
            provider="fake",
            used_prompt="hello",
            latency_ms=10,
        )
        gateway = ModelGateway()
        with mock.patch.object(
            gateway,
            "resolve_provider",
            return_value=FakeProvider(result=fake_result),
        ):
            result = gateway.generate(
                DEFAULT_GPU2_LLM_URL,
                ModelGenerationRequest(prompt="hello", max_new_tokens=16),
            )
        self.assertEqual(result.text, "你好")
        self.assertEqual(result.model, "fake")

    def test_openai_generate_uses_model_override_without_mutating_provider_model(self):
        real_provider = mock.Mock()
        real_provider.generate.return_value = ModelGenerationResult(
            text="ok",
            model="deepseek-v3",
            provider="openai_compatible",
            used_prompt="hello",
            latency_ms=1,
        )
        gateway = ModelGateway()
        with mock.patch.object(
            gateway,
            "resolve_provider",
            return_value=real_provider,
        ):
            gateway.generate(
                "openai://api.openai.com/v1",
                ModelGenerationRequest(prompt="hello", max_new_tokens=16),
                request_model="deepseek-v3",
            )
        self.assertEqual(real_provider.generate.call_count, 1)
        request = real_provider.generate.call_args.args[0]
        self.assertEqual(request.openai_model, "deepseek-v3")

    def test_openai_401_is_model_auth_failed(self):
        from mac_agent_console.providers import openai_provider

        with mock.patch.object(openai_provider.request, "urlopen", side_effect=error.HTTPError(
            url="https://api",
            code=401,
            msg="unauthorized",
            hdrs=None,
            fp=mock.Mock(),
        )) as mock_urlopen:
            # mock body decode fallback
            mock_urlopen.side_effect.fp.read.return_value = b"{\"error\":\"bad\"}"
            provider = openai_provider.OpenAICompatProvider(
                base_url="https://api.openai.com/v1",
                model="gpt-4o-mini",
                api_key="k",
            )
            with self.assertRaises(AppError) as ctx:
                provider.generate(
                    ModelGenerationRequest(prompt="你好", max_new_tokens=8),
                )
            self.assertEqual(ctx.exception.code, "MODEL_AUTH_FAILED")

    def test_openai_non_json_response(self):
        from mac_agent_console.providers import openai_provider

        response = mock.Mock()
        response.read.return_value = b"not-json"
        response.__enter__ = mock.Mock(return_value=response)
        response.__exit__ = mock.Mock(return_value=False)
        with mock.patch.object(openai_provider.request, "urlopen", return_value=response):
            provider = openai_provider.OpenAICompatProvider(
                base_url="https://api.openai.com/v1",
                model="gpt-4o-mini",
                api_key="k",
            )
            with self.assertRaises(AppError):
                provider.health()

    def test_parse_model_override(self):
        gateway = ModelGateway()
        provider = gateway.resolve_provider(
            "openai://api.openai.com/v1?model=gpt-4o-mini",
            model_name="deepseek-v3",
            api_key="x",
        )
        self.assertEqual(provider.config.model, "gpt-4o-mini")


if __name__ == "__main__":
    unittest.main()
