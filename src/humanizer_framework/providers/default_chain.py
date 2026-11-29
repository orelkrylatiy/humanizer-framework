from __future__ import annotations

import os

from .base import Provider
from .cli import OpenCodeCLIProvider
from .harness import HarnessProvider
from .opencode_api import http_compatible_provider, openai_api_provider

_DEFAULT_OPENCODE_MODEL = "openai/gpt-6-luna"
_DEFAULT_OPENAI_API_MODEL = "gpt-4.1-mini"
_DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
_DEFAULT_KIMI_MODEL = "kimi-k2.6"
_DEFAULT_KIMI_FALLBACK_MODEL = "kimi-k3"


def _enabled(name: str, default: bool = True) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", "disabled"}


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

    DeepSeek, OpenCode ChatGPT, direct OpenAI API, then Kimi.
    Set HUMANIZER_OPENCODE_PROXY=keep so the OpenCode legs inherit the
    proxy variables, which is required to reach OpenAI from blocked regions.
    """
    opencode_model = os.environ.get("HUMANIZER_OPENCODE_MODEL", _DEFAULT_OPENCODE_MODEL)
    openai_api_model = os.environ.get("HUMANIZER_OPENAI_API_MODEL", _DEFAULT_OPENAI_API_MODEL)
    keep_proxy = _keep_opencode_proxy()
    providers: list[Provider] = []
    if _enabled("HUMANIZER_DEEPSEEK_ENABLED"):
        providers.append(
            http_compatible_provider(
                provider_id="deepseek",
                provider_name="DeepSeek",
                model=os.environ.get("HUMANIZER_DEEPSEEK_MODEL", _DEFAULT_DEEPSEEK_MODEL),
                base_url=os.environ.get("HUMANIZER_DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
                api_key_env="DEEPSEEK_API_KEY",
            )
        )
    providers.extend(
        [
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
    if _enabled("HUMANIZER_KIMI_ENABLED"):
        kimi_model = os.environ.get("HUMANIZER_KIMI_MODEL", _DEFAULT_KIMI_MODEL)
        kimi_fallback_model = os.environ.get(
            "HUMANIZER_KIMI_FALLBACK_MODEL", _DEFAULT_KIMI_FALLBACK_MODEL
        )
        kimi_base_url = os.environ.get("HUMANIZER_KIMI_BASE_URL", "https://api.moonshot.ai/v1")
        kimi_providers = [
            http_compatible_provider(
                provider_id="kimi",
                provider_name="Moonshot AI",
                model=model,
                base_url=kimi_base_url,
                api_key_env="KIMI_API_KEY",
                # Kimi models require temperature=0.6 here; disable reasoning
                # so short reply-generation budgets yield text.
                extra_payload={"temperature": 0.6, "thinking": {"type": "disabled"}},
            )
            for model in dict.fromkeys((kimi_model, kimi_fallback_model))
        ]
        providers.append(HarnessProvider(kimi_providers))
    return HarnessProvider(providers)
