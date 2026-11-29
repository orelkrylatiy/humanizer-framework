from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..errors import ProviderExecutionError


def _flatten_messages(messages: list[dict[str, str]]) -> str:
    return "\n\n".join(
        f"{message.get('role', 'user').upper()}\n{message.get('content', '')}"
        for message in messages
    )


def _resolve_executable(name: str) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        raise ProviderExecutionError(f"CLI executable {name!r} was not found on PATH")
    return resolved


def _run_command(
    command: list[str],
    *,
    prompt: str,
    timeout_seconds: int,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            input=prompt,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=check,
            timeout=timeout_seconds,
            cwd=cwd,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ProviderExecutionError(
            f"CLI provider timed out after {timeout_seconds} seconds"
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise ProviderExecutionError(f"CLI provider exited with code {exc.returncode}") from exc
    except OSError as exc:
        raise ProviderExecutionError(
            f"Could not start CLI provider ({type(exc).__name__})"
        ) from exc


@dataclass(slots=True)
class CommandProvider:
    """Generic command adapter for callers with an existing text-only CLI."""

    command: list[str]
    name: str = "command"
    timeout_seconds: int = 120
    use_stdin: bool = True
    parser: Callable[[str], str] | None = None

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.4,
        max_tokens: int = 300,
    ) -> str:
        del temperature, max_tokens
        prompt = _flatten_messages(messages)
        command = list(self.command) if self.use_stdin else [*self.command, prompt]
        completed = _run_command(
            command,
            prompt=prompt if self.use_stdin else "",
            timeout_seconds=self.timeout_seconds,
        )
        output = completed.stdout.strip()
        if self.parser is not None:
            output = self.parser(output).strip()
        if not output:
            raise ProviderExecutionError(f"{self.name} returned an empty response")
        return output


class OpenCodeCLIProvider:
    """OpenCode agent-harness adapter using non-interactive JSONL mode.

    ``model`` is intentionally required. OpenCode otherwise falls back to its
    configured default, which may select a different provider than the caller
    expects. A credential can be injected from a named environment variable;
    its value is never stored in framework configuration.
    """

    name = "opencode-cli"

    def __init__(
        self,
        *,
        model: str,
        agent: str | None = None,
        variant: str | None = None,
        timeout_seconds: int = 120,
        executable: str = "opencode",
        credential_source_env: str | None = None,
        credential_source_file: str | Path | None = None,
        credential_source_json_path: str | None = None,
        credential_target_env: str | None = None,
        isolate_credentials: bool = True,
        strip_proxy_environment: bool = True,
        opencode_config: dict[str, object] | None = None,
    ) -> None:
        if "/" not in model:
            raise ValueError("OpenCode model must use the provider/model format")
        source_count = int(bool(credential_source_env)) + int(bool(credential_source_file))
        if source_count > 1:
            raise ValueError("Use only one credential source")
        if bool(source_count) != bool(credential_target_env):
            raise ValueError("A credential source and credential_target_env must be set together")
        if credential_source_file and not credential_source_json_path:
            raise ValueError("credential_source_json_path is required with credential_source_file")
        self.model = model
        self.agent = agent
        self.variant = variant
        self.timeout_seconds = timeout_seconds
        self.executable = executable
        self.credential_source_env = credential_source_env
        self.credential_source_file = credential_source_file
        self.credential_source_json_path = credential_source_json_path
        self.credential_target_env = credential_target_env
        self.isolate_credentials = isolate_credentials
        self.strip_proxy_environment = strip_proxy_environment
        self.opencode_config = dict(opencode_config or {})
        self.last_usage: dict[str, Any] | None = None

    @property
    def command(self) -> list[str]:
        command = [self.executable, "run", "--standalone", "--format", "json"]
        command.extend(["--model", self.model])
        if self.agent:
            command.extend(["--agent", self.agent])
        if self.variant:
            command.extend(["--variant", self.variant])
        return command

    @property
    def use_stdin(self) -> bool:
        return True

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.4,
        max_tokens: int = 300,
    ) -> str:
        del temperature, max_tokens
        prompt = _flatten_messages(messages)
        environment = os.environ.copy()
        # OpenCode owns its subscription/API transport. The surrounding job
        # may set proxy variables for HH requests; inheriting them can route
        # OpenCode through an incompatible proxy and leave it hanging.
        for key in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
        ):
            if self.strip_proxy_environment:
                environment.pop(key, None)
        config = dict(self.opencode_config)
        config["permission"] = {"*": "deny"}
        environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(config, separators=(",", ":"))
        credential = self._load_credential()
        if credential is not None and self.credential_target_env:
            environment[self.credential_target_env] = credential
        with tempfile.TemporaryDirectory(prefix="humanizer-opencode-") as directory:
            if credential is not None and self.isolate_credentials:
                environment["OPENCODE_DB"] = str(Path(directory) / "opencode.db")
            completed = _run_command(
                _replace_executable(self.command),
                prompt=prompt,
                timeout_seconds=self.timeout_seconds,
                cwd=directory,
                env=environment,
                check=False,
            )
        if completed.returncode != 0:
            # The JSONL stream often names the real cause, e.g. provider.auth
            # versus provider.chatgpt-limit. Prefer it over the bare exit code.
            try:
                _parse_opencode_jsonl(completed.stdout)
            except OpenCodeProviderError:
                raise
            except ProviderExecutionError:
                pass
            raise ProviderExecutionError(f"OpenCode CLI завершился с кодом {completed.returncode}")
        output = _parse_opencode_jsonl(completed.stdout)
        self.last_usage = _extract_opencode_usage(completed.stdout)
        if not output:
            raise ProviderExecutionError("OpenCode CLI returned no assistant text")
        return output

    def _load_credential(self) -> str | None:
        from ..env import load_env

        load_env()
        if self.credential_source_env:
            credential = os.environ.get(self.credential_source_env)
            if not credential:
                raise ProviderExecutionError(
                    f"Credential environment variable {self.credential_source_env!r} is not set"
                )
            return credential
        if self.credential_source_file and self.credential_source_json_path:
            try:
                value: object = json.loads(
                    Path(self.credential_source_file).expanduser().read_text(encoding="utf-8")
                )
                for key in self.credential_source_json_path.split("."):
                    if not isinstance(value, dict):
                        raise KeyError(key)
                    value = value[key]
            except (OSError, json.JSONDecodeError, KeyError) as exc:
                raise ProviderExecutionError(
                    "Could not load the configured OpenCode credential source"
                ) from exc
            if not isinstance(value, str) or not value:
                raise ProviderExecutionError("The configured OpenCode credential source is empty")
            return value
        return None


def _replace_executable(command: list[str]) -> list[str]:
    if not command:
        raise ProviderExecutionError("CLI provider command is empty")
    return [_resolve_executable(command[0]), *command[1:]]


class OpenCodeProviderError(ProviderExecutionError):
    """Provider-level failure reported by the OpenCode process itself.

    The exception message carries only the structured error type from the
    OpenCode stream, for example ``provider.auth`` or ``provider.chatgpt-limit``.
    Free-form provider response text stays out of exceptions on purpose.
    """


def _parse_opencode_jsonl(output: str) -> str:
    chunks: list[str] = []
    provider_error: str | None = None
    for line in output.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ProviderExecutionError("OpenCode CLI returned invalid JSONL output") from exc
        part = event.get("part", {})
        if event.get("type") == "text" and isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str) and text:
                chunks.append(text)
        if event.get("type") == "error":
            error = event.get("error", {})
            if isinstance(error, dict):
                kind = error.get("type")
                if isinstance(kind, str) and kind:
                    provider_error = kind
                elif error.get("message"):
                    provider_error = "unknown"
    if provider_error:
        raise OpenCodeProviderError(f"OpenCode provider reported an error ({provider_error})")
    return "".join(chunks).strip()


def _extract_opencode_usage(output: str) -> dict[str, Any] | None:
    """Best-effort extraction; OpenCode event schemas vary by version."""
    totals: dict[str, int | float] = {}
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        candidates = [event]
        for container_key in ("part", "info"):
            container = event.get(container_key)
            if isinstance(container, dict):
                candidates.append(container)

        # Current OpenCode JSONL puts token counts on step-finish.part.tokens.
        # Older versions and API-backed providers may expose usage/tokens at the
        # event or info level instead, so retain those fallbacks.
        for candidate in candidates:
            for key in ("usage", "tokens"):
                value = candidate.get(key)
                if isinstance(value, dict):
                    _merge_usage(totals, value)
            cost = candidate.get("cost")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                totals["cost"] = totals.get("cost", 0) + cost
            elif isinstance(cost, dict):
                _merge_usage(totals, cost)
    return dict(totals) or None


def _merge_usage(totals: dict[str, int | float], usage: dict[str, Any]) -> None:
    aliases = {
        "input": "input_tokens",
        "input_tokens": "input_tokens",
        "prompt_tokens": "input_tokens",
        "output": "output_tokens",
        "output_tokens": "output_tokens",
        "completion_tokens": "output_tokens",
        "reasoning": "reasoning_tokens",
        "reasoning_tokens": "reasoning_tokens",
        "total": "total_tokens",
        "total_tokens": "total_tokens",
    }
    for key, value in usage.items():
        if isinstance(value, dict):
            if key == "cache":
                for cache_key, cache_value in value.items():
                    if isinstance(cache_value, (int, float)) and not isinstance(cache_value, bool):
                        name = f"cache_{cache_key}_tokens"
                        totals[name] = totals.get(name, 0) + cache_value
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        name = aliases.get(key)
        if name:
            totals[name] = totals.get(name, 0) + value
