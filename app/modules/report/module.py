"""Модуль «Статистика»: сводка по задачам чата."""

from __future__ import annotations

from typing import Any

from app.core.filters import Command, PayloadPrefix
from app.core.keyboards import Keyboard, callback_button, payload
from app.core.plugins import Manifest, Module
from app.db import STATUS_DONE, STATUS_OPEN, now_ts
from app.domain.text import shorten
from app.platforms.max.render import bold, escape_md, format_dt, plural

MANIFEST = Manifest(
    name="report",
    title="Статистика",
    version="1.0.0",
    description="Сводка по задачам чата",
    commands=(("/stats", "Статистика по задачам"),),
)


class ReportModule(Module):
    manifest = MANIFEST

    async def setup(self) -> None:
        router = self.router

        @router.message(Command("stats"), priority=10)
        async def cmd_stats(ctx: Any) -> None:
            await ctx.reply(await self._build(ctx.chat_id))

        @router.callback(PayloadPrefix("report:"), priority=10)
        async def on_stats(ctx: Any) -> None:
            await ctx.answer()
            await ctx.reply(await self._build(ctx.chat_id))

    async def _build(self, chat_id: int) -> str:
        counts = await self.app.tasks.stats(chat_id)
        open_tasks = await self.app.tasks.list_tasks(chat_id, STATUS_OPEN)
        done_tasks = await self.app.tasks.list_tasks(chat_id, STATUS_DONE, limit=500)
        overdue = [t for t in open_tasks if t.due_ts and t.due_ts < now_ts()]

        lines = [bold("📊 Статистика чата"), ""]
        lines.append(f"🟢 Открытых: {counts.get(STATUS_OPEN, 0)}")
        lines.append(f"✅ Закрытых: {counts.get(STATUS_DONE, 0)}")
        lines.append(f"⚠️ Просрочено: {len(overdue)}")

        if open_tasks:
            lines.append("")
            lines.append(bold("Ближайшие сроки:"))
            for task in open_tasks[:5]:
                lines.append(f"• #{task.id} {escape_md(shorten(task.title, 45))} — {format_dt(task.due_ts)}")

        if done_tasks:
            total = len(done_tasks)
            with_due = [t for t in done_tasks if t.due_ts and t.done_at]
            in_time = [t for t in with_due if t.done_at <= t.due_ts]
            if with_due:
                percent = round(100 * len(in_time) / len(with_due))
                lines.append("")
                lines.append(f"⏱ В срок закрыто: {len(in_time)} из {len(with_due)} ({percent}%)")
            lines.append(f"📦 Всего закрыто: {total} {plural(total, 'задача', 'задачи', 'задач')}")

        keyboard = Keyboard().row(
            callback_button("🔄 Обновить", payload("report", "stats")),
            callback_button("📋 Все задачи", payload("tasks", "all")),
        )
        self.last_keyboard = keyboard
        return "\n".join(lines)


MODULE = ReportModule
