"""Фильтры обработчиков: команды, текст, состояние, роль.

Фильтр — функция (ctx) -> bool | Awaitable[bool]. Если фильтров несколько,
они объединяются по «И».
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Awaitable, Callable

Filter = Callable[["Any"], bool | Awaitable[bool]]


class Command:
    """Команда вида /start или /start@bot."""

    def __init__(self, *names: str) -> None:
        self.names = {n.lstrip("/").lower() for n in names}

    def __call__(self, ctx: Any) -> bool:
        text = (ctx.text or "").strip()
        if not text.startswith("/"):
            return False
        head = text.split()[0].lstrip("/").split("@")[0].lower()
        return head in self.names

    def __repr__(self) -> str:  # pragma: no cover
        return f"Command({', '.join(sorted(self.names))})"


class TextMatches:
    """Регулярное выражение по тексту сообщения."""

    def __init__(self, pattern: str, flags: int = re.IGNORECASE) -> None:
        self.regex = re.compile(pattern, flags)

    def __call__(self, ctx: Any) -> bool:
        return bool(self.regex.search(ctx.text or ""))


class PayloadPrefix:
    """Payload кнопки начинается с указанного префикса (модуль/действие)."""

    def __init__(self, *prefixes: str) -> None:
        self.prefixes = tuple(prefixes)

    def __call__(self, ctx: Any) -> bool:
        raw = ctx.callback_payload
        return any(raw.startswith(prefix) for prefix in self.prefixes)


class IsAdmin:
    """Только администраторы чата (или BOT_ADMIN_IDS)."""

    async def __call__(self, ctx: Any) -> bool:
        return await ctx.is_admin()


class InState:
    """Пользователь находится в указанном состоянии."""

    def __init__(self, *states: str) -> None:
        self.states = set(states)

    async def __call__(self, ctx: Any) -> bool:
        current = await ctx.state_name()
        return current in self.states


class HasAttachment:
    """Сообщение содержит вложение нужного типа (file, image, ...)."""

    def __init__(self, kind: str) -> None:
        self.kind = kind

    def __call__(self, ctx: Any) -> bool:
        message = ctx.message
        return bool(message and message.find_attachment(self.kind))


class NotBot:
    """Игнорирует сообщения от ботов."""

    def __call__(self, ctx: Any) -> bool:
        user = ctx.user
        return not (user and user.is_bot)


def not_command(ctx: Any) -> bool:
    """Текст не начинается с «/»."""
    return not (ctx.text or "").strip().startswith("/")


async def run_filter(flt: Filter, ctx: Any) -> bool:
    """Выполняет фильтр, поддерживая sync и async."""
    result = flt(ctx)
    if inspect.isawaitable(result):
        return bool(await result)
    return bool(result)


async def match_all(filters: tuple[Filter, ...], ctx: Any) -> bool:
    for flt in filters:
        if not await run_filter(flt, ctx):
            return False
    return True
