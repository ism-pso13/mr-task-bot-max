"""Модуль «Пользователи»: список участников и regex-профили для имён.

В MAX, как и в рабочих чатах, люди пишут «@Иван», «Иван», «@ivan» — единого
username может не быть. Профиль-регулярка позволяет сопоставить любой вариант
с реальным пользователем.
"""

from __future__ import annotations

import re
from typing import Any

from app.core.filters import Command, IsAdmin
from app.core.plugins import Manifest, Module
from app.platforms.max.render import bold, code, escape_md

MANIFEST = Manifest(
    name="users",
    title="Пользователи",
    version="1.0.0",
    description="Участники чата и правила сопоставления имён",
    commands=(
        ("/users", "Участники и профили (админ)"),
        ("/setregex", "Задать правило имени (админ)"),
        ("/delregex", "Удалить правило (админ)"),
        ("/whoami", "Мой user_id"),
    ),
)


class UsersModule(Module):
    manifest = MANIFEST

    async def setup(self) -> None:
        router = self.router

        @router.message(Command("whoami"), priority=10)
        async def cmd_whoami(ctx: Any) -> None:
            user = ctx.user
            name = user.display_name if user else "?"
            await ctx.reply(f"Ваш user_id: {code(str(ctx.user_id))}\nИмя: {escape_md(name)}")

        @router.message(Command("users"), priority=10)
        async def cmd_users(ctx: Any) -> None:
            if not await ctx.is_admin():
                await ctx.reply("Команда доступна администраторам чата.")
                return
            users = await self.app.users.list_users(ctx.chat_id)
            if not users:
                await ctx.reply("Я пока не видел сообщений от участников этого чата.")
                return
            lines = [bold(f"Участники чата ({len(users)}):"), ""]
            for user in users[:40]:
                pattern = await self.app.users.get_regex(ctx.chat_id, user.user_id)
                line = f"• {code(str(user.user_id))} {escape_md(user.display_name)}"
                if user.username:
                    line += f" (@{escape_md(user.username)})"
                if pattern:
                    line += f"\n   правило: {code(pattern)}"
                lines.append(line)
            lines.append("")
            lines.append("Задать правило: /setregex <user_id> <регулярка>")
            await ctx.reply("\n".join(lines))

        @router.message(Command("setregex"), priority=10)
        async def cmd_setregex(ctx: Any) -> None:
            if not await ctx.is_admin():
                await ctx.reply("Команда доступна администраторам чата.")
                return
            parts = (ctx.text or "").split(maxsplit=2)
            if len(parts) < 3 or not parts[1].isdigit():
                await ctx.reply("Формат: `/setregex 12345 Иван|Ваня|ivan`")
                return
            user_id = int(parts[1])
            pattern = parts[2].strip()
            try:
                re.compile(pattern)
            except re.error as exc:
                await ctx.reply(f"Регулярка некорректна: {escape_md(str(exc))}")
                return
            await self.app.users.set_regex(ctx.chat_id, user_id, pattern)
            await ctx.reply(f"✅ Правило сохранено для {code(str(user_id))}: {code(pattern)}")

        @router.message(Command("delregex"), priority=10)
        async def cmd_delregex(ctx: Any) -> None:
            if not await ctx.is_admin():
                await ctx.reply("Команда доступна администраторам чата.")
                return
            parts = (ctx.text or "").split()
            if len(parts) < 2 or not parts[1].isdigit():
                await ctx.reply("Формат: `/delregex 12345`")
                return
            await self.app.users.clear_regex(ctx.chat_id, int(parts[1]))
            await ctx.reply("Правило удалено.")


MODULE = UsersModule
