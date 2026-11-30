"""Модуль-образец: минимальный пример расширения бота.

Скопируйте этот каталог в plugins/my_feature, переименуйте манифест и класс —
и функция появится в боте без единой правки ядра. Всё, что здесь есть,
показывает типичный набор: команда, кнопка, ответ и (по желанию) фоновая задача.
"""

from __future__ import annotations

import random
from typing import Any

from app.core.filters import Command, PayloadPrefix
from app.core.keyboards import Keyboard, callback_button, payload
from app.core.plugins import Manifest, Module

MANIFEST = Manifest(
    name="example",
    title="Пример модуля",
    version="1.0.0",
    description="Образец расширения: команда /ping и кнопка",
    default_enabled=True,
    commands=(("/ping", "Проверка связи"),),
)

TIPS = [
    "Задачу можно поставить одной фразой: «@Иван завтра в 10:00 пришли отчёт».",
    "Кнопка «+1 день» переносит срок, не создавая новую задачу.",
    "Протокол выгружается в XLSX и PDF командой /protocol.",
    "LLM можно не подключать — бот работает на эвристиках.",
]


class ExampleModule(Module):
    """Показывает, как модуль регистрирует обработчики."""

    manifest = MANIFEST

    async def setup(self) -> None:
        router = self.router

        @router.message(Command("ping"), priority=10)
        async def cmd_ping(ctx: Any) -> None:
            keyboard = Keyboard().row(
                callback_button("🎲 Совет", payload("example", "tip")),
            )
            await ctx.reply("🏓 Понг! Модуль example работает.", keyboard)

        @router.callback(PayloadPrefix("example:"), priority=10)
        async def on_callback(ctx: Any) -> None:
            await ctx.answer(notification="Совет отправлен")
            await ctx.reply(f"💡 {random.choice(TIPS)}")


# Точка входа для загрузчика: именно этот атрибут ищет ядро
MODULE = ExampleModule
