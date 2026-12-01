from __future__ import annotations

import json
import math
import os
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


_WRITE_LOCK = threading.Lock()
_SAFE_PROVIDER_FAILURE = re.compile(r"([A-Za-z0-9_.-]{1,80}) \(([A-Za-z0-9_]{1,80})\)\Z")


def _enabled() -> bool:
    return os.environ.get("HUMANIZER_TELEMETRY", "1").strip().lower() not in {
        "0",
        "false",
        "off",
        "no",
    }


def _identifiers_enabled() -> bool:
    return os.environ.get("HUMANIZER_TELEMETRY_IDENTIFIERS", "0").strip().lower() in {
        "1",
        "true",
        "on",
        "yes",
    }


def telemetry_path() -> Path | None:
    if not _enabled():
        return None
    configured = os.environ.get("HUMANIZER_TELEMETRY_PATH")
    if configured:
        return Path(configured).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / ".local" / "share"
    return base / "humanizer-framework" / "telemetry.jsonl"


def _request_fields(request: Any) -> dict[str, Any]:
    context = getattr(request, "context", {}) or {}
    fields: dict[str, Any] = {
        "channel": getattr(request, "channel", None),
        "domain": getattr(request, "domain", None),
        "message_type": str(getattr(request, "message_type", "")),
        "profile": getattr(request, "profile", None),
        "language": getattr(request, "language", None),
    }
    # Идентификаторы собеседников по умолчанию НЕ записываем.
    if _identifiers_enabled():
        for output_key, context_keys in {
            "lead": ("lead", "username", "recipient", "chat"),
            "source_channel": ("source_channel",),
            "case": ("case", "scenario", "flow"),
        }.items():
            for key in context_keys:
                value = context.get(key)
                if isinstance(value, (str, int, float, bool)) and value != "":
                    fields[output_key] = value
                    break
    return fields


_USAGE_FIELDS = {
    "input_tokens",
    "output_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "reasoning_tokens",
    "cached_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
    "cost",
    "cost_usd",
}


def safe_usage(usage: Any) -> dict[str, int | float]:
    """Only allow named numeric counters; never retain raw provider metadata."""
    if not isinstance(usage, dict):
        return {}
    result = {
        key: value
        for key, value in usage.items()
        if key in _USAGE_FIELDS
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and (not isinstance(value, float) or math.isfinite(value))
        and value >= 0
    }
    for group, key in (
        ("completion_tokens_details", "reasoning_tokens"),
        ("prompt_tokens_details", "cached_tokens"),
        ("output_tokens_details", "reasoning_tokens"),
        ("input_tokens_details", "cached_tokens"),
    ):
        nested = usage.get(group)
        if isinstance(nested, dict) and key not in result:
            result.update(safe_usage({key: nested.get(key)}))
    return result


def provider_snapshot(provider: Any) -> dict[str, Any]:
    snapshot_method = getattr(provider, "generation_snapshot", None)
    snapshot = snapshot_method() if callable(snapshot_method) else {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    actual = getattr(provider, "last_provider", None) or provider
    name = (
        snapshot.get("provider")
        or getattr(provider, "last_provider_name", None)
        or getattr(actual, "name", type(actual).__name__)
    )
    model = (
        snapshot.get("model")
        if snapshot
        else getattr(provider, "last_model", None) or getattr(actual, "model", None)
    )
    usage = snapshot.get("usage")
    if usage is None and not snapshot:
        usage = getattr(provider, "last_usage", None) or getattr(actual, "last_usage", None)
    errors = snapshot.get("provider_error_count")
    if errors is None:
        errors = len(getattr(provider, "last_errors", None) or [])
    result: dict[str, Any] = {"provider": str(name)[:120]}
    if model:
        result["model"] = str(model)[:120]
    # Только числовые показатели. Не переносим произвольную строку от API.
    if isinstance(usage, dict):
        result["usage"] = safe_usage(usage)
    if errors:
        result["provider_error_count"] = int(errors)
    failures = snapshot.get("provider_errors")
    if failures is None and not snapshot:
        failures = getattr(provider, "last_errors", None)
    if isinstance(failures, (list, tuple)):
        safe_failures = []
        for failure in failures[:10]:
            if isinstance(failure, str) and (match := _SAFE_PROVIDER_FAILURE.fullmatch(failure)):
                safe_failures.append(f"{match.group(1)} ({match.group(2)})")
        if safe_failures:
            result["provider_errors"] = safe_failures
    details = snapshot.get("provider_attempt_details")
    if isinstance(details, list):
        result["provider_attempt_details"] = [
            {
                "provider": str(item["provider"])[:80],
                "model": str(item.get("model") or "")[:120],
                "elapsed_ms": item["elapsed_ms"],
                "status": item["status"],
                "usage": safe_usage(item.get("usage")),
                **(
                    {"error": item["error"]}
                    if isinstance(item.get("error"), str)
                    and _SAFE_PROVIDER_FAILURE.fullmatch(item["error"])
                    else {}
                ),
            }
            for item in details[:20]
            if isinstance(item, dict)
            and isinstance(item.get("provider"), str)
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", item["provider"])
            and isinstance(item.get("elapsed_ms"), int)
            and item.get("status") in {"success", "error"}
        ]
    return result


def write_generation_event(
    request: Any,
    *,
    started_at: datetime,
    status: str,
    provider: Any,
    elapsed_ms: int,
    calls: int,
    attempts: int,
    repair_attempted: bool,
    rewritten: bool = False,
    issues: list[Any] | None = None,
    error: BaseException | None = None,
    usage_calls: list[dict[str, Any]] | None = None,
    accepted_snapshot: dict[str, Any] | None = None,
    provider_calls: list[dict[str, Any]] | None = None,
) -> None:
    path = telemetry_path()
    if path is None:
        return
    event: dict[str, Any] = {
        "schema_version": 4,
        "event": "generation",
        "timestamp": started_at.isoformat(),
        "project": os.environ.get("HUMANIZER_PROJECT") or Path.cwd().name,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "calls": calls,
        "attempts": attempts,
        "repair_attempted": repair_attempted,
        "rewritten": rewritten,
        **_request_fields(request),
        **(accepted_snapshot if accepted_snapshot is not None else provider_snapshot(provider)),
    }
    if provider_calls:
        details = [
            item for call in provider_calls for item in call.get("provider_attempt_details", [])
        ]
        if details:
            event["provider_attempt_details"] = details[:40]
        failures = [
            failure for call in provider_calls for failure in call.get("provider_errors", [])
        ]
        count = sum(call.get("provider_error_count", 0) for call in provider_calls)
        if count:
            event["provider_error_count"] = count
        if failures:
            event["provider_errors"] = failures[:10]
    if issues is not None:
        event["issues"] = [getattr(issue, "code", "unknown") for issue in issues]
    if usage_calls:
        safe_calls: list[dict[str, Any]] = []
        totals: dict[tuple[str, str], dict[str, int | float]] = {}
        for call in usage_calls:
            provider_name = str(call.get("provider", "unknown"))[:120]
            model_name = str(call.get("model", "unknown"))[:120]
            usage = call.get("usage")
            numeric_usage = safe_usage(usage)
            safe_calls.append(
                {
                    "provider": provider_name,
                    "model": model_name,
                    "usage": numeric_usage,
                    "status": call.get("status", "success"),
                }
            )
            bucket = totals.setdefault((provider_name, model_name), {})
            for key, value in numeric_usage.items():
                bucket[key] = bucket.get(key, 0) + value
        event["usage_calls"] = safe_calls
        event["usage_totals"] = [
            {"provider": provider_name, "model": model_name, **usage}
            for (provider_name, model_name), usage in totals.items()
        ]
    if error is not None:
        event["error_type"] = type(error).__name__
        # Текст исключения принципиально не сохраняем: некоторые SDK
        # включают в него URL с ключами и содержимое запроса.
        event["error"] = "details_redacted"
        # Коды валидатора безопасны и позволяют отличить сетевой сбой
        # модели от результата, который модель вернула, но который нельзя отправить.
        issues = getattr(error, "issues", ())
        codes = sorted(
            {
                str(issue.code)
                for issue in issues
                if isinstance(getattr(issue, "code", None), str)
                and re.fullmatch(r"[a-z][a-z0-9_]{0,79}", issue.code)
            }
        )
        if codes:
            event["validation_issue_codes"] = codes[:20]
    try:
        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str)
        with _WRITE_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(payload + "\n")
    except (OSError, TypeError, ValueError):
        # Сбой записи телеметрии не блокирует генерацию.
        return


def now_utc() -> datetime:
    return datetime.now(UTC)
