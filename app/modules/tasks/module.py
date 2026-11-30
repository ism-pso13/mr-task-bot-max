"""Модуль задач: авто-определение, черновики, напоминания, сводка."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.keyboards import callback_button, payload
from app.core.plugins import Manifest, Module
from app.core.scheduler import Job
from app.db import STATUS_OPEN, now_ts
from app.domain.text import shorten
from app.modules.tasks import views
from app.modules.tasks.handlers import register_handlers
from app.modules.tasks.service import TaskService
from app.platforms.max.render import bold, escape_md, format_dt, plural

log = logging.getLogger(__name__)

MANIFEST = Manifest(
    name="tasks",
    title="Задачи",
    version="1.0.0",
    description="Собирает задачи из сообщений чата, ведёт сроки и напоминает",
    commands=(
        ("/tasks", "Мои задачи"),
        ("/all", "Все задачи чата"),
        ("/done", "Закрыть задачу по номеру"),
        ("/due", "Изменить срок задачи"),
        ("/repeat", "Повтор задачи: каждый день, по пятницам…"),
        ("/menu", "Главное меню"),
    ),
)


class TasksModule(Module):
    """Основная функция бота — задачи."""

    manifest = MANIFEST

    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self.service = TaskService(app)

    async def setup(self) -> None:
        register_handlers(self)
        log.debug("Модуль tasks: обработчики зарегистрированы")

    def jobs(self) -> list[Job]:
        return [
            Job(
                name="tasks-reminders",
                func=self.check_reminders,
                every=max(self.settings.due_check_interval, 30),
            ),
            Job(name="tasks-digest", func=self.send_digest, daily_at=self.settings.remind_at),
            Job(
                name="tasks-waiting-drafts",
                func=self.nudge_admins,
                every=max(self.settings.admin_review_minutes * 60, 300),
            ),
        ]

    # --- фоновая работа ---

    def _is_quiet(self) -> bool:
        """Ночью не будим: напоминания ждут утра."""
        hour = datetime.now(ZoneInfo(self.settings.timezone)).hour
        start, end = self.settings.quiet_from, self.settings.quiet_to
        if start == end:
            return False
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end

    async def check_reminders(self) -> None:
        if self._is_quiet():
            return
        window = max(self.settings.due_catchup_minutes, 5)
        for task, kind in await self.service.collect_reminders(window):
            text = views.reminder_text(task, kind)
            keyboard = views.tasks_list_keyboard([task])
            delivered = await self.app.notify.notify_assignee(task, text, keyboard)
            if delivered == "none":
                log.warning("Напоминание по задаче #%s не доставлено", task.id)
                continue
            await self.service.mark_reminded(task.id, kind)
            log.info("Напоминание (%s) по задаче #%s → %s", kind, task.id, delivered)

    async def send_digest(self) -> None:
        """Ежедневная сводка: что горит сегодня и что просрочено."""
        chats = await self.app.tasks.list_chats_with_open()
        for chat_id in chats:
            flags = await self.app.chat_settings.get(chat_id)
            if not flags.get("digest_enabled", True):
                continue
            tasks = await self.app.tasks.list_tasks(chat_id, STATUS_OPEN)
            if not tasks:
                continue
            tz = ZoneInfo(self.settings.timezone)
            today_end = int(
                datetime.now(tz).replace(hour=23, minute=59, second=59).timestamp()
            )
            today = [t for t in tasks if t.due_ts and t.due_ts <= today_end]
            overdue = [t for t in today if t.due_ts and t.due_ts < now_ts()]
            lines = [bold("☀️ Сводка на день"), ""]
            if overdue:
                lines.append(f"⚠️ Просрочено: {len(overdue)}")
                for task in overdue[:5]:
                    lines.append(f"• #{task.id} {escape_md(shorten(task.title, 50))} — {format_dt(task.due_ts)}")
                lines.append("")
            if today:
                lines.append(f"📅 На сегодня: {len(today)} {plural(len(today), 'задача', 'задачи', 'задач')}")
                for task in today[:7]:
                    lines.append(f"• #{task.id} {escape_md(shorten(task.title, 50))} — {format_dt(task.due_ts)}")
            else:
                lines.append("На сегодня сроков нет.")
            if not overdue and not today:
                lines.append(f"Всего открытых: {len(tasks)}")
            try:
                await self.app.client.send_message(
                    text="\n".join(lines),
                    chat_id=chat_id,
                    format="markdown",
                )
            except Exception:
                log.exception("Не удалось отправить сводку в чат %s", chat_id)

    async def nudge_admins(self) -> None:
        """Напоминает администраторам о черновиках, ждущих одобрения."""
        drafts = await self.service.waiting_drafts(self.settings.admin_review_minutes)
        for draft in drafts:
            key = f"draft_nudge:{draft.id}"
            if await self.app.db.get_meta(key):
                continue
            keyboard = views.draft_keyboard(draft, is_admin=True)
            try:
                await self.app.client.send_message(
                    text=(
                        f"⏳ Черновик #{draft.id} ждёт подтверждения: "
                        f"{escape_md(shorten(draft.title, 80))}"
                    ),
                    chat_id=draft.chat_id,
                    attachments=keyboard.to_attachments(),
                    format="markdown",
                )
            except Exception:
                log.exception("Не удалось напомнить о черновике #%s", draft.id)
                continue
            await self.app.db.set_meta(key, "1")


# Точка входа для загрузчика модулей
MODULE = TasksModule
