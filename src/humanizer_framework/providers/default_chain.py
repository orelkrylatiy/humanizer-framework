from __future__ import annotations

import os

from .base import Provider
from .cli import OpenCodeCLIProvider
from .harness import HarnessProvider
from .opencode_api import openai_api_provider
from .zai_http import ZaiAnthropicProvider

_DEFAULT_OPENCODE_MODEL = "openai/gpt-5.6-luna-fast"
_DEFAULT_OPENAI_API_MODEL = "gpt-4.1-mini"


def _keep_opencode_proxy() -> bool:
    """HUMANIZER_OPENCODE_PROXY=keep передаёт переменные прокси ногам OpenCode.

    По умолчанию ноги OpenCode убирают HTTP_PROXY и HTTPS_PROXY из окружения,
    чтобы рабочие задания не тянули их через несовместимый прокси. Доступ к
    OpenAI из региона с блокировкой требует внешнего выхода, поэтому для
    таких сетей ставьте keep.
    """
    value = os.environ.get("HUMANIZER_OPENCODE_PROXY", "").strip().lower()
    return value in {"keep", "1", "true"}


def default_provider() -> Provider:
    """Ordered fallback chain used as the framework's generation backend.

    GLM first, then OpenCode with subscription auth, then direct OpenAI API.
    Set HUMANIZER_OPENCODE_PROXY=keep so the OpenCode legs inherit the
    proxy variables, which is required to reach OpenAI from blocked regions.
    """
    opencode_model = os.environ.get("HUMANIZER_OPENCODE_MODEL", _DEFAULT_OPENCODE_MODEL)
    openai_api_model = os.environ.get("HUMANIZER_OPENAI_API_MODEL", _DEFAULT_OPENAI_API_MODEL)
    keep_proxy = _keep_opencode_proxy()
    return HarnessProvider(
        [
            ZaiAnthropicProvider(),
            OpenCodeCLIProvider(
                model=opencode_model,
                strip_proxy_environment=not keep_proxy,
            ),
            openai_api_provider(
                openai_api_model,
                credential_source_env="OPENAI_API_KEY",
                strip_proxy_environment=not keep_proxy,
            ),
        ]
    )
