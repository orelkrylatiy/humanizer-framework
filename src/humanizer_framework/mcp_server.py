"""MCP server exposing the framework as a generation resource.

Запуск (stdio-транспорт):

    .venv/bin/python -m humanizer_framework.mcp_server

Вызывающий агент (например OpenClaw) получает инструмент
``generate_reply`` и отправляет исходящие сообщения через цепочку
провайдеров с валидацией. Текст ответа не копится в логах сервера.

Зависимости: ``pip install -e '.[mcp]'``. Модуль ``mcp`` импортируется
лениво, поэтому сама библиотека остаётся без обязательных зависимостей.
"""

from __future__ import annotations

import json
from typing import Any

from .env import load_env


def _result(text: str, *, ok: bool = True, **extra: Any) -> str:
    """JSON envelope so structured clients can branch on ok/error."""
    return json.dumps({"ok": ok, "text": text, **extra}, ensure_ascii=False)


def _as_dialogue(items: list[dict[str, Any]] | None) -> list[tuple[str, str]] | None:
    """Map JSON dialogue entries to (role, text) pairs accepted by write()."""
    if not items:
        return None
    pairs: list[tuple[str, str]] = []
    for item in items:
        role = str(item.get("role", "user"))
        text = str(item.get("text", item.get("message", "")))
        pairs.append((role, text))
    return pairs


def register(mcp: Any) -> None:
    """Attach framework tools to a FastMCP instance."""

    @mcp.tool(
        description=(
            "Сгенерировать естественный человеческий ответ для переписки "
            "(Telegram, Profi, hh и другие каналы). Используй этот инструмент "
            "для исходящих сообщений вместо того, чтобы писать текст самому: "
            "ответ планируется, генерируется цепочкой моделей и проходит "
            "проверку фактов и стиля. Параметры: what - чего должно достичь "
            "сообщение обычным языком; channel - profi, hh, telegram, repetit "
            "или generic; message_type - outreach, application, channel_post, "
            "chat_reply, follow_up, scheduling, objection; dialogue - история "
            "переписки списком {role, text}, где role 'user' это собеседник "
            "и 'assistant' это наш бот; facts - проверенные факты (имена, "
            "числа, расписание) единственным источником истины; "
            "business_rules - список запретов и правил. Возвращает JSON: "
            "{ok, text} либо {ok: false, error} - при ok: false текст "
            "отправлять нельзя, предложи собеседнику другой ответ или "
            "попробуй ещё раз с уточнённым what."
        )
    )
    def generate_reply(
        what: str,
        channel: str = "generic",
        message_type: str = "chat_reply",
        profile: str = "default",
        language: str = "ru",
        dialogue: list[dict[str, Any]] | None = None,
        facts: dict[str, Any] | None = None,
        business_rules: list[str] | None = None,
    ) -> str:
        """One-call validated generation; see the Russian description."""
        from .errors import GenerationError
        from .quick import write

        try:
            result = write(
                what,
                channel=channel,
                message_type=message_type,
                language=language,
                profile=profile,
                facts=facts,
                dialogue=_as_dialogue(dialogue),
                business_rules=business_rules,
            )
        except GenerationError as exc:
            return _result("", ok=False, error=str(exc), kind=type(exc).__name__)
        except ValueError as exc:
            return _result("", ok=False, error=str(exc), kind="InvalidRequest")
        provider = getattr(result, "provider", None)
        issues = getattr(result, "issues", [])
        return _result(
            str(result),
            provider=provider,
            rewritten=bool(getattr(result, "rewritten", False)),
            issues_count=len(issues),
        )


def main() -> None:
    """Load env, register tools, serve over stdio."""
    load_env()
    try:  # mcp >= 2 renamed FastMCP to MCPServer; the surface matches
        from mcp.server.mcpserver import MCPServer as _Server
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]
        except ImportError:  # pragma: no cover - guarded by extra
            raise SystemExit(
                "mcp is not installed: run pip install -e '.[mcp]' "
                "(or uv pip install --python .venv mcp)"
            ) from None
    mcp = _Server("humanizer")
    register(mcp)
    mcp.run()


if __name__ == "__main__":
    main()
