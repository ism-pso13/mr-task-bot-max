"""Уведомления исполнителю: личное сообщение с откатом в чат.

MAX позволяет боту писать в личный диалог только тому, кто сам его начал
(нажал «Написать» у бота). Поэтому отправка в ЛС — попытка, а не гарантия:

  * если ЛС доступна — исполнитель получает личное напоминание;
  * если нет — сообщение уходит в чат, чтобы задача не потерялась;
  * неудача запоминается (chat_users.dm_ok), чтобы не тратить запросы.

Так бот не спамит ошибками и не теряет напоминания.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.core.keyboards import Keyboard
from app.platforms.max.client import MaxAPIError

if TYPE_CHECKING:  # pragma: no cover
    from app.core.app import BotApp
    from app.db import Task

log = logging.getLogger(__name__)


class NotifyService:
    """Единая точка отправки напоминаний конкретному человеку."""

    def __init__(self, app: "BotApp") -> None:
        self.app = app
        self.settings = app.settings

    async def _dm_allowed(self, chat_id: int, user_id: int) -> bool:
        if not self.settings.dm_reminders:
            return False
        flags = await self.app.chat_settings.get(chat_id)
        if not flags.get("dm_reminders", True):
            return False
        return await self.app.users.get_dm_ok(chat_id, user_id)

    async def send_dm(
        self,
        chat_id: int,
        user_id: int,
        text: str,
        keyboard: Keyboard | None = None,
    ) -> bool:
        """Пытается отправить личное сообщение. True — доставлено."""
        if not user_id:
            return False
        try:
            await self.app.client.send_message(
                text=text,
                user_id=user_id,
                attachments=keyboard.to_attachments() if keyboard is not None else None,
                format="markdown",
            )
            return True
        except MaxAPIError as exc:
            log.info("ЛС пользователю %s недоступна (%s) — переключаюсь на чат", user_id, exc)
            await self.app.users.set_dm_ok(chat_id, user_id, False)
            return False

    async def notify_assignee(
        self,
        task: "Task",
        text: str,
        keyboard: Keyboard | None = None,
        chat_fallback_text: str | None = None,
    ) -> str:
        """Напоминание исполнителю. Возвращает, куда ушло: 'dm' | 'chat' | 'none'."""
        chat_id = task.chat_id
        assignee_id = task.assignee_id

        if assignee_id and await self._dm_allowed(chat_id, assignee_id):
            if await self.send_dm(chat_id, assignee_id, text, keyboard):
                return "dm"

        if not self.settings.dm_fallback_to_chat:
            return "none"

        fallback = chat_fallback_text or text
        try:
            await self.app.client.send_message(
                text=fallback,
                chat_id=chat_id,
                attachments=keyboard.to_attachments() if keyboard is not None else None,
                format="markdown",
            )
            return "chat"
        except MaxAPIError as exc:
            log.error("Не удалось отправить напоминание в чат %s: %s", chat_id, exc)
            return "none"

    async def notify_user(self, chat_id: int, user_id: int, text: str, keyboard: Keyboard | None = None) -> str:
        """Сообщение конкретному человеку без привязки к задаче."""
        if await self._dm_allowed(chat_id, user_id) and await self.send_dm(chat_id, user_id, text, keyboard):
            return "dm"
        if not self.settings.dm_fallback_to_chat:
            return "none"
        try:
            await self.app.client.send_message(
                text=text,
                chat_id=chat_id,
                attachments=keyboard.to_attachments() if keyboard is not None else None,
                format="markdown",
            )
            return "chat"
        except MaxAPIError as exc:
            log.error("Не удалось отправить сообщение в чат %s: %s", chat_id, exc)
            return "none"

    async def stats(self) -> dict[str, Any]:
        """Сколько участников доступны для личных сообщений."""
        row = await self.app.db.fetchone(
            "SELECT COUNT(*) AS total, SUM(CASE WHEN dm_ok = 1 THEN 1 ELSE 0 END) AS ok FROM chat_users"
        )
        total = int(row["total"] or 0) if row else 0
        ok = int(row["ok"] or 0) if row else 0
        return {"users": total, "dm_available": ok}
