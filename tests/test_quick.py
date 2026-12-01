import pytest
from unittest.mock import patch

from humanizer_framework import (
    ClaudeCodeCLIProvider,
    MockProvider,
    ProviderExecutionError,
    VoiceProfile,
    default_provider,
    write,
)
from humanizer_framework.providers import HarnessProvider
from humanizer_framework.providers import claude_cli as claude_cli_module


def test_write_returns_validated_text_and_sends_goal():
    long_enough = (
        "Здравствуйте, Ольга! Занимаюсь математикой с учениками 5-9 классов, "
        "готовлю по школьной программе и олимпиадам. На первом занятии разберём "
        "пробелы и составим план подготовки.\n\nКогда удобно начать?"
    )
    provider = MockProvider([long_enough])
    result = write(
        "Первый отклик репетитора математики: показать релевантность",
        channel="profi",
        domain="tutoring",
        message_type="outreach",
        language="ru",
        facts={"client_name": "Ольга", "grades": "5-9"},
        provider=provider,
    )
    assert isinstance(result, str)
    assert result.valid
    assert "математик" in result
    goal_block = "\n".join(m["content"] for m in provider.calls[0])
    assert "Цель сообщения - Первый отклик репетитора математики" in goal_block


def test_write_maps_dialogue_roles():
    provider = MockProvider(["Отвечаю по делу, без лишних деталей."])
    write(
        "Ответить на вопрос клиента о цене",
        channel="profi",
        dialogue=[("user", "Сколько стоит занятие?"), ("me", "Здравствтуйте!"), "Ок"],
        provider=provider,
    )
    roles = [m["role"] for m in provider.calls[0] if m["role"] in {"user", "assistant"}]
    # trailing "user" is the fixed final instruction turn appended by build_prompt
    assert roles == ["user", "assistant", "user", "user"]


def test_write_respects_message_type_and_facts_flow():
    provider = MockProvider(["Хорошо, тогда жду ваше сообщение с деталями."])
    write(
        "Подтвердить договорённость",
        message_type="chat_reply",
        facts={"subject": "химия"},
        voice=VoiceProfile(id="maxim", description="short", examples=["Начнём?"]),
        provider=provider,
    )
    joined = "\n".join(m["content"] for m in provider.calls[0])
    assert "химия" in joined and "Начнём?" in joined


def test_default_provider_chain_order(monkeypatch):
    monkeypatch.setenv("HUMANIZER_ENV_FILE", "/nonexistent/humanizer-test.env")
    monkeypatch.delenv("HUMANIZER_KIMI_MODEL", raising=False)
    for leg in ("DEEPSEEK", "ZAI", "OPENAI", "KIMI"):
        monkeypatch.setenv(f"HUMANIZER_{leg}_ENABLED", "1")
    chain = default_provider()
    assert isinstance(chain, HarnessProvider)
    assert [(p.name, p.model, p.timeout_seconds) for p in chain.providers] == [
        ("deepseek-http", "deepseek-flash", 15),
        ("zai-http", "glm-5.3-flash", 25),
        ("openai-http", "gpt-4.1-mini", 20),
        ("kimi-http", "kimi-k3.1-pro", 45),
    ]


def test_default_provider_loads_config_before_building_chain(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "HUMANIZER_DEEPSEEK_ENABLED=0\n"
        "HUMANIZER_ZAI_ENABLED=0\n"
        "HUMANIZER_OPENAI_ENABLED=1\n"
        "HUMANIZER_OPENAI_TIMEOUT=12\n"
        "HUMANIZER_KIMI_ENABLED=0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HUMANIZER_ENV_FILE", str(env_file))
    for key in (
        "HUMANIZER_DEEPSEEK_ENABLED",
        "HUMANIZER_ZAI_ENABLED",
        "HUMANIZER_OPENAI_ENABLED",
        "HUMANIZER_OPENAI_TIMEOUT",
        "HUMANIZER_KIMI_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)
    try:
        chain = default_provider()
        assert [(p.name, p.timeout_seconds) for p in chain.providers] == [("openai-http", 12)]
    finally:
        # load_env writes to os.environ; restore keys initially absent too.
        import os

        for key in (
            "HUMANIZER_DEEPSEEK_ENABLED",
            "HUMANIZER_ZAI_ENABLED",
            "HUMANIZER_OPENAI_ENABLED",
            "HUMANIZER_OPENAI_TIMEOUT",
            "HUMANIZER_KIMI_ENABLED",
        ):
            os.environ.pop(key, None)


def test_claude_cli_command_build():
    provider = ClaudeCodeCLIProvider(model="sonnet")
    assert provider.command == ["claude", "-p", "--output-format", "text", "--model", "sonnet"]
    assert ClaudeCodeCLIProvider().command == ["claude", "-p", "--output-format", "text"]


def test_claude_cli_empty_response_fails(monkeypatch):
    import subprocess

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, returncode=0, stdout="   ", stderr="")

    monkeypatch.setattr(claude_cli_module, "_run_command", fake_run)
    provider = ClaudeCodeCLIProvider()
    with (
        patch("humanizer_framework.providers.cli._resolve_executable", return_value="claude"),
        pytest.raises(ProviderExecutionError, match="empty"),
    ):
        provider.generate([{"role": "user", "content": "hi"}])


def test_claude_cli_returns_text(monkeypatch):
    import subprocess

    def fake_run(command, **kwargs):
        assert "SYSTEM" in kwargs["prompt"]
        return subprocess.CompletedProcess(command, returncode=0, stdout="Готовый ответ\n")

    monkeypatch.setattr(claude_cli_module, "_run_command", fake_run)
    with patch("humanizer_framework.providers.cli._resolve_executable", return_value="claude"):
        out = ClaudeCodeCLIProvider().generate(
            [{"role": "system", "content": "policy"}, {"role": "user", "content": "задача"}]
        )
    assert out == "Готовый ответ"
