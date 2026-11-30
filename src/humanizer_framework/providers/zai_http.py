from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from ..env import load_env
from ..errors import HTTPProviderError, ProviderExecutionError

_DEFAULT_KEY_ENV_VARS = ("ZAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")


@dataclass(slots=True)
class ZaiAnthropicProvider:
    """Direct-HTTP provider for the Anthropic-compatible Z.AI endpoint.

    Talks straight to ``{base_url}/v1/messages`` (no subprocess), enables
    GLM thinking for models that require it, and resolves
    the key from the first set env var in ``api_key_env``. Never logs or
    embeds the key value in errors.
    """

    model: str = "glm-5.3-flash"
    base_url: str = "https://api.z.ai/api/anthropic"
    api_key_env: tuple[str, ...] = _DEFAULT_KEY_ENV_VARS
    api_key: str | None = None
    timeout_seconds: int = 120
    max_tokens_floor: int = 16000
    name: str = "zai-http"
    thinking: str | None = "enabled"
    send_temperature: bool = True
    temperature_override: float | None = None
    max_tokens_override: int | None = None
    last_usage: dict | None = field(init=False, default=None)

    def _resolve_key(self) -> str:
        if self.api_key:
            return self.api_key
        load_env()
        for var in self.api_key_env:
            value = os.environ.get(var)
            if value:
                return value
        names = ", ".join(self.api_key_env)
        raise ProviderExecutionError(f"zai-http: no API key found (checked env vars: {names})")

    @staticmethod
    def _post(url: str, payload: dict, headers: dict[str, str], timeout: int) -> dict:
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.4,
        max_tokens: int = 300,
    ) -> str:
        self.last_usage = None
        key = self._resolve_key()
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        rest = [m for m in messages if m["role"] != "system"]
        user = "\n\n".join(f"[{m['role'].upper()}]\n{m['content']}" for m in rest)
        payload = {
            "model": self.model,
            "system": system,
            "max_tokens": (
                self.max_tokens_override
                if self.max_tokens_override is not None
                else max(self.max_tokens_floor, max_tokens)
            ),
            "messages": [{"role": "user", "content": user}],
        }
        if self.send_temperature:
            payload["temperature"] = (
                self.temperature_override if self.temperature_override is not None else temperature
            )
        if self.thinking is not None:
            payload["thinking"] = {"type": self.thinking}
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
            "Authorization": f"Bearer {key}",
        }
        try:
            data = self._post(
                self.base_url.rstrip("/") + "/v1/messages", payload, headers, self.timeout_seconds
            )
        except urllib.error.HTTPError as exc:
            raise HTTPProviderError(self.name, exc.code) from exc
        except ProviderExecutionError:
            raise
        except Exception as exc:
            raise ProviderExecutionError(f"zai-http request failed ({type(exc).__name__})") from exc
        usage = data.get("usage")
        self.last_usage = dict(usage) if isinstance(usage, dict) else None
        if data.get("stop_reason") not in {None, "end_turn", "stop_sequence"}:
            raise ProviderExecutionError("zai-http returned an incomplete response")
        text = "".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        ).strip()
        if not text:
            raise ProviderExecutionError(f"zai-http returned empty text for model {self.model}")
        return text
