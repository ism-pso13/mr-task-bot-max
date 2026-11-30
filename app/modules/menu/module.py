"""Модуль «Меню»: приветствие, справка и диагностика.

Справка собирается динамически из команд загруженных модулей — при
добавлении нового плагина она обновится сама.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.filters import Command, IsAdmin, PayloadPrefix
from app.core.keyboards import Keyboard, callback_button, payload
from app.core.plugins import Manifest, Module
from app.platforms.max.render import bold, escape_md

log = logging.getLogger(__name__)

MANIFEST = Manifest(
    name="menu",
    title="Меню и справка",
    version="1.0.0",
    description="Приветствие, /help, /status",
    commands=(
        ("/start", "Начать работу"),
        ("/help", "Что умеет бот"),
        ("/status", "Состояние бота (для админов)"),
    ),
)


def main_keyboard() -> Keyboard:
    kb = Keyboard()
    kb.row(
        callback_button("📋 Мои задачи", payload("tasks", "mine")),
        callback_button("🗂 Все задачи", payload("tasks", "all")),
    )
    kb.row(
        callback_button("📊 Статистика", payload("report", "stats")),
        callback_button("📄 Протокол", payload("protocol", "export")),
    )
    return kb


HELP_INTRO = """Я собираю задачи из сообщений рабочего чата в MAX.

Как поставить задачу — просто напишите в чат:
«@Иван завтра в 16:00 пришли отчёт»
Я предложу черновик, вы подтвердите кнопкой.

Понимаю сроки: сегодня, завтра, послезавтра, через 2 дня, до пятницы,
25.12, 25 декабря, к 16:30, в 9 вечера, до конца недели."""


class MenuModule(Module):
    """Точка входа: /start, /help, /status."""

    manifest = MANIFEST

    async def setup(self) -> None:
        router = self.router

        @router.message(Command("start", "help"), priority=5)
        async def cmd_help(ctx: Any) -> None:
            commands = self.app.loader.commands()
            lines = [HELP_INTRO, "", bold("Команды:")]
            for command in commands:
                lines.append(f"/{command['name']} — {escape_md(command['description'])}")
            lines.append("")
            lines.append("Кнопки ниже — быстрый доступ.")
            await ctx.reply("\n".join(lines), main_keyboard())

        @router.message(Command("status"), priority=5, )
        async def cmd_status(ctx: Any) -> None:
            if not await ctx.is_admin():
                await ctx.reply("Команда доступна администраторам чата.")
                return
            health = await ctx.app.health()
            modules = health["modules"]["loaded"]
            failed = health["modules"]["failed"]
            lines = [
                bold("Состояние бота"),
                f"⏱ Аптайм: {health['uptime']} с",
                f"🚚 Транспорт: {health['transport']}",
                f"🤖 LLM: {health['llm']['provider']} — {'ok' if health['llm']['ok'] else 'ошибка'}",
                f"🧩 Модули ({len(modules)}): {', '.join(f'{n} v{v}' for n, v in modules.items()) or 'нет'}",
            ]
            if failed:
                lines.append(f"⚠️ Не загрузились: {', '.join(failed)}")
            lines.append(f"💡 {escape_md(health['llm']['note'])}")
            await ctx.reply("\n".join(lines))

        @router.callback(PayloadPrefix("menu:"), priority=5)
        async def on_menu(ctx: Any) -> None:
            await ctx.answer()
            await ctx.reply(HELP_INTRO, main_keyboard())


MODULE = MenuModule
