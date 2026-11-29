from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from ..env import load_env
from ..errors import ProviderExecutionError


@dataclass(slots=True)
class OpenAICompatibleHTTPProvider:
    """Direct HTTP provider for OpenAI-compatible chat completion APIs."""

    name: str
    model: str
    base_url: str
    api_key_env: str
    extra_payload: dict[str, object] = field(default_factory=dict)
    timeout_seconds: int = 120
    last_usage: dict | None = field(init=False, default=None)

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.4,
        max_tokens: int = 300,
    ) -> str:
        load_env()
        api_key = os.environ.get(self.api_key_env)
        if not api_key:
            raise ProviderExecutionError(f"{self.name}: API key is not configured")
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            **self.extra_payload,
        }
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
            raise ProviderExecutionError(
                f"{self.name} request failed (HTTP {exc.code})"
            ) from exc
        except Exception as exc:
            raise ProviderExecutionError(
                f"{self.name} request failed ({type(exc).__name__})"
            ) from exc
        usage = data.get("usage")
        self.last_usage = dict(usage) if isinstance(usage, dict) else None
        choices = data.get("choices") or []
        message = choices[0].get("message", {}) if choices else {}
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ProviderExecutionError(f"{self.name} returned empty text")
        return content.strip()
