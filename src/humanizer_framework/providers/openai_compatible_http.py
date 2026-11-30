from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from ..env import load_env
from ..errors import HTTPProviderError, ProviderExecutionError


@dataclass(slots=True)
class OpenAICompatibleHTTPProvider:
    """Direct HTTP provider for OpenAI-compatible chat completion APIs."""

    name: str
    model: str
    base_url: str
    api_key_env: str
    extra_payload: dict[str, object] = field(default_factory=dict)
    timeout_seconds: int = 120
    send_temperature: bool = True
    max_tokens_floor: int = 0
    max_tokens_override: int | None = None
    last_usage: dict | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        reserved = {"model", "messages", "max_tokens", "stream", "tools", "tool_choice"}
        if reserved.intersection(self.extra_payload):
            raise ValueError("extra_payload cannot override reserved request fields")

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.4,
        max_tokens: int = 300,
    ) -> str:
        self.last_usage = None
        load_env()
        api_key = os.environ.get(self.api_key_env)
        if not api_key:
            raise ProviderExecutionError(f"{self.name}: API key is not configured")
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": (
                self.max_tokens_override
                if self.max_tokens_override is not None
                else max(self.max_tokens_floor, max_tokens)
            ),
            **self.extra_payload,
        }
        if self.send_temperature:
            payload.setdefault("temperature", temperature)
        request = urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise HTTPProviderError(self.name, exc.code) from exc
        except Exception as exc:
            raise ProviderExecutionError(
                f"{self.name} request failed ({type(exc).__name__})"
            ) from exc
        if not isinstance(data, dict):
            raise ProviderExecutionError(f"{self.name} returned an invalid response")
        usage = data.get("usage")
        self.last_usage = dict(usage) if isinstance(usage, dict) else None
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderExecutionError(f"{self.name} returned no choices")
        choice = choices[0]
        if choice.get("finish_reason") != "stop":
            raise ProviderExecutionError(f"{self.name} returned an incomplete response")
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ProviderExecutionError(f"{self.name} returned empty text")
        return content.strip()
