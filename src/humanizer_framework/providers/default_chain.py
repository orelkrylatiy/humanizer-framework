from __future__ import annotations

import os

from ..env import load_env
from .base import Provider
from .harness import HarnessProvider
from .openai_compatible_http import OpenAICompatibleHTTPProvider
from .zai_http import ZaiAnthropicProvider


def _enabled(name: str) -> bool:
    return os.environ.get(name, "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
        "disabled",
    }


def _timeout(name: str, default: int) -> int:
    value = int(os.environ.get(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


def default_provider() -> HarnessProvider:
    """Independent HTTP legs, tried in order; no local agent or CLI required."""
    load_env()
    providers: list[Provider] = []
    if _enabled("HUMANIZER_DEEPSEEK_ENABLED"):
        providers.append(
            OpenAICompatibleHTTPProvider(
                name="deepseek-http",
                model=os.environ.get("HUMANIZER_DEEPSEEK_MODEL", "deepseek-flash"),
                base_url=os.environ.get(
                    "HUMANIZER_DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"
                ),
                api_key_env="DEEPSEEK_API_KEY",
                timeout_seconds=_timeout("HUMANIZER_DEEPSEEK_TIMEOUT", 15),
                send_temperature=False,
                extra_payload={"thinking": {"type": "disabled"}},
            )
        )
    if _enabled("HUMANIZER_ZAI_ENABLED"):
        providers.append(
            ZaiAnthropicProvider(
                model=os.environ.get("HUMANIZER_ZAI_MODEL", "glm-5.3-flash"),
                base_url=os.environ.get("HUMANIZER_ZAI_BASE_URL", "https://api.z.ai/api/anthropic"),
                timeout_seconds=_timeout("HUMANIZER_ZAI_TIMEOUT", 25),
            )
        )
    if _enabled("HUMANIZER_OPENAI_ENABLED"):
        providers.append(
            OpenAICompatibleHTTPProvider(
                name="openai-http",
                model=os.environ.get("HUMANIZER_OPENAI_API_MODEL", "gpt-4.1-mini"),
                base_url=os.environ.get("HUMANIZER_OPENAI_BASE_URL", "https://api.openai.com/v1"),
                api_key_env="OPENAI_API_KEY",
                timeout_seconds=_timeout("HUMANIZER_OPENAI_TIMEOUT", 20),
            )
        )
    if _enabled("HUMANIZER_KIMI_ENABLED"):
        model = os.environ.get("HUMANIZER_KIMI_MODEL", "kimi-k3")
        # K3 always reasons and has fixed sampling. Legacy K2 models have
        # a different API contract; do not send K2 parameters to K3.
        k3 = model.lower().startswith("kimi-k3")
        providers.append(
            OpenAICompatibleHTTPProvider(
                name="kimi-http",
                model=model,
                base_url=os.environ.get("HUMANIZER_KIMI_BASE_URL", "https://api.moonshot.ai/v1"),
                api_key_env="KIMI_API_KEY",
                timeout_seconds=_timeout("HUMANIZER_KIMI_TIMEOUT", 45),
                send_temperature=not k3,
                max_tokens_floor=16000 if k3 else 0,
                extra_payload=(
                    {"reasoning_effort": "low"}
                    if k3
                    else {"temperature": 0.6, "thinking": {"type": "disabled"}}
                ),
            )
        )
    return HarnessProvider(providers)
