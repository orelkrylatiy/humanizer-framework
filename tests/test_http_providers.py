import json
import urllib.error
from unittest.mock import patch

import pytest

from humanizer_framework.errors import HTTPProviderError, ProviderExecutionError
from humanizer_framework.providers import default_provider
from humanizer_framework.providers.openai_compatible_http import OpenAICompatibleHTTPProvider
from humanizer_framework.telemetry import provider_snapshot


def _chain(monkeypatch):
    monkeypatch.setenv("HUMANIZER_ENV_FILE", "/nonexistent/humanizer-test.env")
    for leg in ("DEEPSEEK", "ZAI", "OPENAI", "KIMI"):
        monkeypatch.setenv(f"HUMANIZER_{leg}_ENABLED", "1")
        monkeypatch.setenv(f"{leg}_API_KEY", f"secret-{leg}")
    return default_provider()


class Response:
    def __init__(self, content="Да", finish_reason="stop"):
        self.payload = {
            "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
            "usage": {"total_tokens": 10},
        }

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return json.dumps(self.payload).encode()


@pytest.mark.parametrize(
    ("name", "parameters"),
    [
        ("deepseek-http", {"thinking": {"type": "disabled"}, "max_tokens": 400}),
        ("openai-http", {"temperature": 0.2, "max_tokens": 400}),
        ("kimi-http", {"reasoning_effort": "low", "max_tokens": 16000}),
    ],
)
def test_model_specific_http_payload(monkeypatch, name, parameters):
    provider = next(p for p in _chain(monkeypatch).providers if p.name == name)
    messages = [{"role": "user", "content": "Ответь"}]
    with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
        assert provider.generate(messages, temperature=0.2, max_tokens=400) == "Да"
    request = urlopen.call_args.args[0]
    payload = json.loads(request.data)
    assert payload == {"model": provider.model, "messages": messages, **parameters}
    assert request.full_url == provider.base_url + "/chat/completions"
    assert urlopen.call_args.kwargs["timeout"] == provider.timeout_seconds
    assert provider.last_usage == {"total_tokens": 10}


@pytest.mark.parametrize("reason", ["length", "content_filter", "tool_calls", None])
def test_incomplete_response_is_rejected(monkeypatch, reason):
    provider = _chain(monkeypatch).providers[0]
    with (
        patch("urllib.request.urlopen", return_value=Response(finish_reason=reason)),
        pytest.raises(ProviderExecutionError, match="incomplete"),
    ):
        provider.generate([])


def test_http_error_is_sanitized_and_chain_falls_back(monkeypatch):
    chain = _chain(monkeypatch)
    calls = []

    def failover(request, timeout):
        calls.append(request.full_url)
        if "deepseek" in request.full_url or "z.ai" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 429, "secret body", None, None)
        if "openai" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 503, "secret body", None, None)
        return Response()

    with patch("urllib.request.urlopen", side_effect=failover):
        assert chain.generate([]) == "Да"
    snapshot = provider_snapshot(chain)
    assert len(calls) == 4
    assert snapshot["provider"] == "kimi-http"
    assert snapshot["provider_errors"] == [
        "deepseek-http (HTTP_429)",
        "zai-http (HTTP_429)",
        "openai-http (HTTP_503)",
    ]
    assert [item["status"] for item in snapshot["provider_attempt_details"]] == [
        "error",
        "error",
        "error",
        "success",
    ]
    assert "secret" not in repr(snapshot)


def test_failed_chain_does_not_reuse_previous_success(monkeypatch):
    chain = _chain(monkeypatch)
    with patch("urllib.request.urlopen", return_value=Response()):
        assert chain.generate([]) == "Да"
    with (
        patch("urllib.request.urlopen", side_effect=TimeoutError("secret")),
        pytest.raises(ProviderExecutionError),
    ):
        chain.generate([])
    snapshot = provider_snapshot(chain)
    assert snapshot["provider"] == "harness"
    assert "model" not in snapshot
    assert "usage" not in snapshot
    assert snapshot["provider_error_count"] == 4


def test_http_status_is_preserved_without_body(monkeypatch):
    provider = _chain(monkeypatch).providers[0]
    with (
        patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.HTTPError("url", 401, "secret", None, None),
        ),
        pytest.raises(HTTPProviderError) as caught,
    ):
        provider.generate([])
    assert caught.value.status_code == 401
    assert "secret" not in str(caught.value)


def test_extra_payload_cannot_replace_framework_messages():
    with pytest.raises(ValueError, match="reserved"):
        OpenAICompatibleHTTPProvider(
            "test", "test", "https://example.test", "TEST_KEY", extra_payload={"messages": []}
        )


def test_kimi_settings_are_independent_of_model_name(monkeypatch):
    monkeypatch.setenv("HUMANIZER_KIMI_MODEL", "custom-model")
    monkeypatch.setenv("HUMANIZER_KIMI_REASONING_EFFORT", "high")
    monkeypatch.setenv("HUMANIZER_KIMI_THINKING", "omit")
    monkeypatch.setenv("HUMANIZER_KIMI_TEMPERATURE", "omit")
    monkeypatch.setenv("HUMANIZER_KIMI_MAX_TOKENS", "8192")
    monkeypatch.setenv("HUMANIZER_KIMI_TIMEOUT", "90")
    provider = _chain(monkeypatch).providers[-1]
    with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
        provider.generate([], max_tokens=400)
    payload = json.loads(urlopen.call_args.args[0].data)
    assert payload == {
        "model": "custom-model",
        "messages": [],
        "reasoning_effort": "high",
        "max_tokens": 8192,
    }
    assert urlopen.call_args.kwargs["timeout"] == 90


def test_http_options_can_be_omitted_or_overridden(monkeypatch):
    monkeypatch.setenv("HUMANIZER_DEEPSEEK_THINKING", "omit")
    monkeypatch.setenv("HUMANIZER_DEEPSEEK_TEMPERATURE", "0.5")
    monkeypatch.setenv("HUMANIZER_DEEPSEEK_MAX_TOKENS_FLOOR", "1000")
    monkeypatch.setenv("HUMANIZER_KIMI_REASONING_EFFORT", "omit")
    monkeypatch.setenv("HUMANIZER_KIMI_TEMPERATURE", "request")
    monkeypatch.setenv("HUMANIZER_KIMI_MAX_TOKENS_FLOOR", "0")
    chain = _chain(monkeypatch)
    with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
        chain.providers[0].generate([], temperature=0.2, max_tokens=400)
        payload = json.loads(urlopen.call_args.args[0].data)
        assert "thinking" not in payload
        assert payload["temperature"] == 0.5
        assert payload["max_tokens"] == 1000
        chain.providers[-1].generate([], temperature=0.2, max_tokens=400)
        payload = json.loads(urlopen.call_args.args[0].data)
        assert "reasoning_effort" not in payload
        assert payload["temperature"] == 0.2
        assert payload["max_tokens"] == 400


def test_zai_options_are_configurable(monkeypatch):
    monkeypatch.setenv("HUMANIZER_ZAI_THINKING", "disabled")
    monkeypatch.setenv("HUMANIZER_ZAI_TEMPERATURE", "omit")
    monkeypatch.setenv("HUMANIZER_ZAI_MAX_TOKENS", "2048")
    provider = _chain(monkeypatch).providers[1]
    response = {"content": [{"type": "text", "text": "Да"}], "stop_reason": "end_turn"}
    with patch.object(type(provider), "_post", return_value=response) as post:
        assert provider.generate([]) == "Да"
    payload = post.call_args.args[1]
    assert payload["thinking"] == {"type": "disabled"}
    assert "temperature" not in payload
    assert payload["max_tokens"] == 2048


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("HUMANIZER_KIMI_REASONING_EFFORT", "invalid"),
        ("HUMANIZER_KIMI_THINKING", "invalid"),
        ("HUMANIZER_KIMI_TEMPERATURE", "nan"),
        ("HUMANIZER_KIMI_MAX_TOKENS", "0"),
        ("HUMANIZER_KIMI_MAX_TOKENS_FLOOR", "-1"),
        ("HUMANIZER_KIMI_TIMEOUT", "0"),
    ],
)
def test_invalid_config_is_rejected(monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match=key):
        _chain(monkeypatch)


def test_failed_leg_keeps_billed_usage(monkeypatch, tmp_path):
    from humanizer_framework import CommunicationFramework
    from humanizer_framework.models import CommunicationRequest

    path = tmp_path / "events.jsonl"
    monkeypatch.setenv("HUMANIZER_TELEMETRY_PATH", str(path))
    chain = _chain(monkeypatch)
    chain.providers = [chain.providers[0], chain.providers[2]]
    partial = Response(finish_reason="length")
    partial.payload["usage"] = {
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "completion_tokens_details": {"reasoning_tokens": 7, "secret": "private"},
    }
    success = Response(content="Привет. Помогу разобраться с задачей.")
    success.payload["usage"] = {"prompt_tokens": 30, "completion_tokens": 5}

    def respond(request, timeout):
        return partial if "deepseek" in request.full_url else success

    with patch("urllib.request.urlopen", side_effect=respond):
        CommunicationFramework(provider=chain, provider_attempts=1).generate(
            CommunicationRequest(channel="telegram", domain="generic", message_type="chat_reply")
        )
    event = json.loads(path.read_text())
    totals = {item["provider"]: item for item in event["usage_totals"]}
    assert totals["deepseek-http"]["reasoning_tokens"] == 7 * event["calls"]
    assert totals["openai-http"]["completion_tokens"] == 5 * event["calls"]
    assert event["usage_calls"][0]["status"] == "error"
    assert event["usage_calls"][1]["status"] == "success"
    assert "private" not in path.read_text()
