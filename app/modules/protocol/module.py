"""Модуль «Протокол»: выгрузка задач в XLSX/PDF и импорт из XLSX."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.filters import Command, HasAttachment, PayloadPrefix, not_command
from app.core.keyboards import Keyboard, callback_button, payload
from app.core.plugins import Manifest, Module
from app.db import STATUS_CANCELED, STATUS_DONE, STATUS_OPEN
from app.domain import parse_due, safe_filename
from app.modules.protocol import export as protocol_export
from app.platforms.max.render import escape_md

log = logging.getLogger(__name__)

MANIFEST = Manifest(
    name="protocol",
    title="Протокол",
    version="1.0.0",
    description="Выгрузка задач в XLSX/PDF и импорт из XLSX",
    commands=(("/protocol", "Протокол задач: XLSX или PDF"),),
)


class ProtocolModule(Module):
    manifest = MANIFEST

    async def setup(self) -> None:
        router = self.router

        @router.message(Command("protocol"), priority=10)
        async def cmd_protocol(ctx: Any) -> None:
            parts = (ctx.text or "").lower().split()
            fmt = parts[1] if len(parts) > 1 else "xlsx"
            if fmt not in {"xlsx", "pdf", "excel"}:
                await ctx.reply("Формат: `/protocol xlsx` или `/protocol pdf`")
                return
            await self._export(ctx, "pdf" if fmt == "pdf" else "xlsx")

        @router.callback(PayloadPrefix("protocol:"), priority=10)
        async def on_protocol(ctx: Any) -> None:
            await ctx.answer()
            await self._export(ctx, "xlsx")

        @router.message(HasAttachment("file"), priority=30)
        async def on_file(ctx: Any) -> Any:
            """Импорт задач из присланного XLSX (только администратор)."""
            attachment = ctx.message.find_attachment("file") if ctx.message else None
            if not attachment:
                return False
            file_payload = attachment.get("payload") or {}
            filename = str(file_payload.get("filename") or "import.xlsx")
            if not filename.lower().endswith((".xlsx", ".xlsm")):
                return False
            if not await ctx.is_admin():
                await ctx.reply("Импорт задач доступен администраторам чата.")
                return True
            url = file_payload.get("url")
            if not url:
                await ctx.reply("Не удалось получить ссылку на файл.")
                return True
            await ctx.typing()
            try:
                data = await ctx.client.download(url)
                rows = protocol_export.parse_xlsx(data, self.settings.timezone)
            except Exception as exc:
                log.exception("Ошибка импорта протокола")
                await ctx.reply(f"Не удалось прочитать файл: {escape_md(str(exc))}")
                return True
            if not rows:
                await ctx.reply("В файле не нашлось задач.")
                return True

            limit = self.settings.protocol_max_rows
            created = 0
            for row in rows[:limit]:
                assignee_id = None
                if row.get("assignee"):
                    user = await self.app.users.resolve_alias(ctx.chat_id, row["assignee"])
                    assignee_id = user.user_id if user else None
                due = parse_due(row["due"], self.settings.timezone) if row.get("due") else None
                task_id = await self.app.tasks.create(
                    chat_id=ctx.chat_id,
                    author_id=ctx.user_id,
                    title=row["title"],
                    assignee_id=assignee_id,
                    assignee_raw=row.get("assignee"),
                    due_ts=due.ts if due and due.found else None,
                    due_text=row.get("due"),
                )
                if row.get("status") in {"закрыта", "done", "закрыто", "выполнена"}:
                    await self.app.tasks.set_status(task_id, STATUS_DONE)
                created += 1
            await ctx.reply(f"📥 Импортировано задач: {created}")

    async def _export(self, ctx: Any, fmt: str) -> None:
        tasks = await self.app.tasks.list_tasks(ctx.chat_id, status=None, limit=self.settings.protocol_max_rows)
        if not tasks:
            await ctx.reply("В этом чате ещё нет задач — протокол пуст.")
            return

        names: dict[int, str] = {}
        for user in await self.app.users.list_users(ctx.chat_id):
            names[user.user_id] = user.display_name

        tz = self.settings.timezone
        stamp = datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%d_%H%M")
        try:
            if fmt == "pdf":
                data = protocol_export.build_pdf(tasks, names, tz)
                filename = safe_filename(f"protocol_{stamp}.pdf")
            else:
                data = protocol_export.build_xlsx(tasks, names, tz)
                filename = safe_filename(f"protocol_{stamp}.xlsx")
        except ImportError as exc:
            await ctx.reply(f"Для экспорта нужна библиотека: {escape_md(str(exc))}")
            return
        except Exception:
            log.exception("Ошибка формирования протокола")
            await ctx.reply("Не удалось сформировать протокол. Подробности в логах бота.")
            return

        keyboard = Keyboard().row(
            callback_button("📊 XLSX", payload("protocol", "xlsx")),
            callback_button("📄 PDF", payload("protocol", "pdf")),
        )
        await ctx.send_file(
            filename=filename,
            data=data,
            caption=f"📄 Протокол: {len(tasks)} задач",
            keyboard=keyboard,
        )


MODULE = ProtocolModule
