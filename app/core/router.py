"""Роутер: регистрация обработчиков и их вызов.

Каждый модуль получает собственный Router (app.router.child("имя")),
поэтому модули не зависят друг от друга и легко удаляются.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.core.filters import Filter, match_all

log = logging.getLogger(__name__)

HandlerFunc = Callable[["Any"], Awaitable[Any]]


@dataclass(slots=True)
class Handler:
    """Обработчик одного события."""

    func: HandlerFunc
    event_types: tuple[str, ...] = ("message_created",)
    filters: tuple[Filter, ...] = ()
    priority: int = 100
    name: str = ""
    module: str = ""

    def __repr__(self) -> str:  # pragma: no cover
        return f"Handler({self.name or self.func.__name__}, {self.event_types}, p={self.priority})"


class Router:
    """Набор обработчиков с общим префиксом имени."""

    def __init__(self, name: str = "root", parent: "Router | None" = None) -> None:
        self.name = name
        self.parent = parent
        self._handlers: list[Handler] = []
        self._children: list[Router] = []

    # --- построение дерева ---

    def child(self, name: str) -> "Router":
        router = Router(f"{self.name}.{name}" if self.name != "root" else name, parent=self)
        self._children.append(router)
        return router

    def include(self, router: "Router") -> None:
        router.parent = self
        self._children.append(router)

    # --- регистрация ---

    def _register(
        self,
        func: HandlerFunc,
        event_types: tuple[str, ...],
        filters: tuple[Filter, ...],
        priority: int,
        name: str,
    ) -> HandlerFunc:
        handler = Handler(
            func=func,
            event_types=event_types,
            filters=filters,
            priority=priority,
            name=name or getattr(func, "__name__", ""),
            module=self.name,
        )
        self._handlers.append(handler)
        return func

    def message(
        self,
        *filters: Filter,
        priority: int = 100,
        name: str = "",
    ) -> Callable[[HandlerFunc], HandlerFunc]:
        """Обработчик новых сообщений (message_created)."""

        def decorator(func: HandlerFunc) -> HandlerFunc:
            return self._register(func, ("message_created",), filters, priority, name)

        return decorator

    def edited(self, *filters: Filter, priority: int = 100) -> Callable[[HandlerFunc], HandlerFunc]:
        def decorator(func: HandlerFunc) -> HandlerFunc:
            return self._register(func, ("message_edited",), filters, priority, "")

        return decorator

    def callback(self, *filters: Filter, priority: int = 100) -> Callable[[HandlerFunc], HandlerFunc]:
        """Обработчик нажатий на inline-кнопки (message_callback)."""

        def decorator(func: HandlerFunc) -> HandlerFunc:
            return self._register(func, ("message_callback",), filters, priority, "")

        return decorator

    def event(
        self,
        *event_types: str,
        filters: tuple[Filter, ...] = (),
        priority: int = 100,
    ) -> Callable[[HandlerFunc], HandlerFunc]:
        """Обработчик произвольных событий MAX (bot_started, user_added, ...)."""

        def decorator(func: HandlerFunc) -> HandlerFunc:
            return self._register(func, tuple(event_types), filters, priority, "")

        return decorator

    # --- выполнение ---

    def flatten(self) -> list[Handler]:
        """Все обработчики дерева, отсортированные по приоритету."""
        result = list(self._handlers)
        for child in self._children:
            result.extend(child.flatten())
        return result

    async def dispatch(self, ctx: Any) -> bool:
        """Вызывает первый подходящий обработчик.

        Возвращает True, если событие обработано (обработчик вернул не False).
        """
        handlers = sorted(self.flatten(), key=lambda h: (h.priority,))
        for handler in handlers:
            if handler.event_types and ctx.update_type not in handler.event_types:
                continue
            try:
                if not await match_all(handler.filters, ctx):
                    continue
            except Exception:
                log.exception("Ошибка в фильтре обработчика %s", handler.name)
                continue
            try:
                result = await handler.func(ctx)
            except Exception:
                log.exception("Ошибка в обработчике %s (%s)", handler.name, handler.module)
                await ctx.notify_error()
                return True
            if result is False:
                continue
            return True
        return False
