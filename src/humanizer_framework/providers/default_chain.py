from __future__ import annotations

import math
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


def _integer(name: str, default: int, *, minimum: int = 0) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def _optional_tokens(prefix: str) -> int | None:
    name = f"{prefix}_MAX_TOKENS"
    if not os.environ.get(name, "").strip():
        return None
    return _integer(name, 0, minimum=1)


def _thinking(prefix: str, default: str) -> str | None:
    name = f"{prefix}_THINKING"
    value = os.environ.get(name, default).strip().lower()
    if value in {"", "omit"}:
        return None
    if value not in {"enabled", "disabled"}:
        raise ValueError(f"{name} must be enabled, disabled or omit")
    return value


def _temperature(prefix: str, default: str) -> tuple[bool, float | None]:
    name = f"{prefix}_TEMPERATURE"
    value = os.environ.get(name, default).strip().lower()
    if value in {"", "omit"}:
        return False, None
    if value == "request":
        return True, None
    try:
        number = float(value)
    except ValueError:
        raise ValueError(f"{name} must be request, omit or a number") from None
    if not math.isfinite(number) or not 0 <= number <= 2:
        raise ValueError(f"{name} must be between 0 and 2")
    return True, number


def _http_provider(
    leg: str,
    *,
    model: str,
    base_url: str,
    timeout: int,
    model_env: str = "MODEL",
    thinking: str = "omit",
    reasoning: str = "omit",
    temperature: str = "request",
    tokens_floor: int = 0,
) -> OpenAICompatibleHTTPProvider:
    prefix = f"HUMANIZER_{leg}"
    payload: dict[str, object] = {}
    thinking_value = _thinking(prefix, thinking)
    if thinking_value is not None:
        payload["thinking"] = {"type": thinking_value}
    effort = os.environ.get(f"{prefix}_REASONING_EFFORT", reasoning).strip().lower()
    if effort not in {"", "omit"}:
        if effort not in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError(f"{prefix}_REASONING_EFFORT is not a recognized level")
        payload["reasoning_effort"] = effort
    send_temperature, fixed_temperature = _temperature(prefix, temperature)
    if fixed_temperature is not None:
        payload["temperature"] = fixed_temperature
    return OpenAICompatibleHTTPProvider(
        name=f"{leg.lower()}-http",
        model=os.environ.get(f"{prefix}_{model_env}", model),
        base_url=os.environ.get(f"{prefix}_BASE_URL", base_url),
        api_key_env=f"{leg}_API_KEY",
        timeout_seconds=_integer(f"{prefix}_TIMEOUT", timeout, minimum=1),
        send_temperature=send_temperature,
        max_tokens_floor=_integer(f"{prefix}_MAX_TOKENS_FLOOR", tokens_floor),
        max_tokens_override=_optional_tokens(prefix),
        extra_payload=payload,
    )


def default_provider() -> HarnessProvider:
    """Independent HTTP legs; settings come from env, not model-name branches."""
    load_env()
    providers: list[Provider] = []
    if _enabled("HUMANIZER_DEEPSEEK_ENABLED"):
        providers.append(
            _http_provider(
                "DEEPSEEK",
                model="deepseek-flash",
                base_url="https://api.deepseek.com/v1",
                timeout=15,
                thinking="disabled",
                temperature="omit",
            )
        )
    if _enabled("HUMANIZER_ZAI_ENABLED"):
        prefix = "HUMANIZER_ZAI"
        send_temperature, fixed_temperature = _temperature(prefix, "request")
        providers.append(
            ZaiAnthropicProvider(
                model=os.environ.get("HUMANIZER_ZAI_MODEL", "glm-5.3-flash"),
                base_url=os.environ.get("HUMANIZER_ZAI_BASE_URL", "https://api.z.ai/api/anthropic"),
                timeout_seconds=_integer(f"{prefix}_TIMEOUT", 25, minimum=1),
                thinking=_thinking(prefix, "enabled"),
                send_temperature=send_temperature,
                temperature_override=fixed_temperature,
                max_tokens_floor=_integer(f"{prefix}_MAX_TOKENS_FLOOR", 16000),
                max_tokens_override=_optional_tokens(prefix),
            )
        )
    if _enabled("HUMANIZER_OPENAI_ENABLED"):
        providers.append(
            _http_provider(
                "OPENAI",
                model="gpt-4.1-mini",
                model_env="API_MODEL",
                base_url="https://api.openai.com/v1",
                timeout=20,
            )
        )
    if _enabled("HUMANIZER_KIMI_ENABLED"):
        providers.append(
            _http_provider(
                "KIMI",
                model="kimi-k3.1-pro",
                base_url="https://api.moonshot.ai/v1",
                timeout=45,
                reasoning="low",
                temperature="omit",
                tokens_floor=16000,
            )
        )
    return HarnessProvider(providers)
