#!/usr/bin/env python3
"""Живая проверка ног провайдеров на реальных API.

Офлайн-тесты pytest работают на заглушках и не зависят от ключей и сети.
Этот скрипт проверяет каждую ногу цепочки по отдельности, затем полную
генерацию для каждой ноги и всей цепочки. Модели и таймауты берутся
из default_provider. Ключи читаются стандартным load_env и не печатаются.

Запуск из корня репозитория.

    python scripts/check_legs.py            # все ноги и полная цепочка
    python scripts/check_legs.py --no-e2e   # только ноги
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from humanizer_framework.env import load_env  # noqa: E402

load_env()

from humanizer_framework import (  # noqa: E402
    CommunicationFramework,
    Message,
    tutoring_request,
)
from humanizer_framework.errors import HTTPProviderError  # noqa: E402
from humanizer_framework.providers import default_provider  # noqa: E402

PROMPT = [{"role": "user", "content": "Ответь только словом Да, без пояснений."}]


def error_label(exc: Exception) -> str:
    if isinstance(exc, HTTPProviderError):
        return f"HTTP {exc.status_code}"
    return type(exc).__name__


def check_leg(provider) -> bool:
    label = f"{provider.name} [{getattr(provider, 'model', '-')}]"
    started = time.monotonic()
    try:
        text = provider.generate(list(PROMPT), max_tokens=400)
        if text.strip().lower().rstrip(".!") != "да":
            raise ValueError("Unexpected smoke-test answer")
    except Exception as exc:  # отчёт вместо падения, ошибки провайдеров без секретов
        elapsed = (time.monotonic() - started) * 1000
        print(f"  FAIL {label:<36} {elapsed:6.0f} ms   {error_label(exc)}")
        return False
    elapsed = (time.monotonic() - started) * 1000
    preview = " ".join(text.split())[:60]
    print(f"  OK   {label:<36} {elapsed:6.0f} ms   {preview!r}")
    return True


def check_chain(provider, label: str) -> bool:
    request = tutoring_request(
        channel="telegram",
        message_type="chat_reply",
        profile="informatics",
        conversation=[Message("user", "Привет. Поможешь с информатикой?")],
        context={"subjects": ["информатика"]},
    )
    framework = CommunicationFramework(provider=provider, provider_attempts=1)
    started = time.monotonic()
    try:
        text = framework.generate(request)
    except Exception as exc:
        elapsed = (time.monotonic() - started) * 1000
        print(f"  FAIL {label:<36} {elapsed:6.0f} ms   {error_label(exc)}")
        return False
    elapsed = (time.monotonic() - started) * 1000
    answered_by = text.provider
    preview = " ".join(text.split())[:120]
    print(f"  OK   {label:<36} {elapsed:6.0f} ms   ответила нога {answered_by}")
    print(f"       {preview!r}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Проверяет каждую ногу провайдера по отдельности и полную цепочку"
    )
    parser.add_argument("--no-e2e", action="store_true", help="только ноги, без генерации")
    parser.add_argument("--timeout", type=int, help="переопределить таймаут всех ног в секундах")
    args = parser.parse_args()
    if args.timeout is not None and args.timeout < 1:
        parser.error("--timeout must be positive")

    # Отдельная метка проекта в телеметрии, чтобы находить события проверки.
    os.environ.setdefault("HUMANIZER_PROJECT", "leg-check")

    chain = default_provider()
    print(f"Ноги цепочки ({len(chain.providers)}):")
    results = []
    for provider in chain.providers:
        if args.timeout is not None:
            provider.timeout_seconds = args.timeout
        ok = check_leg(provider)
        results.append(ok)
        if ok and not args.no_e2e:
            results.append(check_chain(provider, provider.name + " e2e"))

    if not args.no_e2e:
        print("Полная генерация CommunicationFramework.generate:")
        results.append(check_chain(chain, "chain"))

    failed = results.count(False)
    if failed:
        print(f"Итог. {failed} из {len(results)} проверок не прошли")
        return 1
    print("Итог. Все проверки прошли")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
