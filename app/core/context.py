"""Контекст обработчика: единый API для модулей.

Модуль не работает с HTTP напрямую — он вызывает ctx.reply / ctx.send /
ctx.edit / ctx.answer. Если появится второй мессенджер, достаточно
реализовать такой же Context, и модули останутся без изменений.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.core.keyboards import Keyboard
from app.platforms.max.client import MaxAPIError
from app.platforms.max.types import Callback, Message, Update, UserRef

if TYPE_CHECKING:  # pragma: no cover
    from app.core.app import BotApp

log = logging.getLogger(__name__)

MAX_TEXT_LIMIT = 4000


class Context:
    """Обёртка над событием MAX с удобными действиями."""

    def __init__(self, app: "BotApp", update: Update) -> None:
        self.app = app
        self.settings = app.settings
        self.client = app.client
        self.update = update
        self._answered = False

    # --- данные события ---

    @property
    def update_type(self) -> str:
        return self.update.update_type

    @property
    def message(self) -> Message | None:
        return self.update.message

    @property
    def callback(self) -> Callback | None:
        return self.update.callback

    @property
    def callback_payload(self) -> str:
        return self.update.callback.payload if self.update.callback else ""

    @property
    def chat_id(self) -> int | None:
        return self.update.chat_id

    @property
    def user(self) -> UserRef | None:
        return self.update.from_user

    @property
    def user_id(self) -> int:
        return self.update.user_id

    @property
    def text(self) -> str:
        return self.update.text

    @property
    def is_group(self) -> bool:
        return not (self.message and self.message.is_dialog)

    # --- отправка ---

    async def reply(
        self,
        text: str,
        keyboard: Keyboard | None = None,
        format: str = "markdown",
        notify: bool = True,
    ) -> dict[str, Any] | None:
        """Ответ в тот же чат."""
        return await self.send(text, keyboard=keyboard, format=format, notify=notify)

    async def send(
        self,
        text: str,
        chat_id: int | None = None,
        user_id: int | None = None,
        keyboard: Keyboard | None = None,
        format: str = "markdown",
        notify: bool = True,
    ) -> dict[str, Any] | None:
        target_chat = chat_id if chat_id is not None else self.chat_id
        attachments = keyboard.to_attachments() if keyboard is not None else None
        try:
            if target_chat is not None:
                return await self.client.send_message(
                    text=text[:MAX_TEXT_LIMIT],
                    chat_id=target_chat,
                    attachments=attachments,
                    format=format,
                    notify=notify,
                )
            if user_id is not None or self.user_id:
                return await self.client.send_message(
                    text=text[:MAX_TEXT_LIMIT],
                    user_id=user_id or self.user_id,
                    attachments=attachments,
                    format=format,
                    notify=notify,
                )
        except MaxAPIError as exc:
            log.error("Не удалось отправить сообщение: %s", exc)
            return None
        log.warning("Не удалось определить адресата сообщения")
        return None

    async def send_to_user(
        self, user_id: int, text: str, keyboard: Keyboard | None = None, format: str = "markdown"
    ) -> dict[str, Any] | None:
        """Личное сообщение пользователю."""
        return await self.send(text, user_id=user_id, keyboard=keyboard, format=format)

    async def edit(
        self,
        text: str,
        keyboard: Keyboard | None = None,
        format: str = "markdown",
        message_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Редактирует сообщение (по умолчанию — то, на которое нажали)."""
        mid = message_id or (self.message.mid if self.message else "")
        if not mid:
            return await self.reply(text, keyboard=keyboard, format=format)
        attachments = keyboard.to_attachments() if keyboard is not None else None
        try:
            return await self.client.edit_message(mid, text=text, attachments=attachments, format=format)
        except MaxAPIError as exc:
            log.warning("Не удалось отредактировать сообщение (%s), отправляю новое", exc)
            return await self.reply(text, keyboard=keyboard, format=format)

    async def answer(
        self,
        notification: str | None = None,
        text: str | None = None,
        keyboard: Keyboard | None = None,
    ) -> None:
        """Реакция на нажатие кнопки: всплывающая подсказка и/или сообщение."""
        callback = self.callback
        if callback is None:
            return
        message: dict[str, Any] | None = None
        if text:
            message = {"text": text[:MAX_TEXT_LIMIT], "format": "markdown"}
            if keyboard is not None:
                message["attachments"] = keyboard.to_attachments()
        try:
            await self.client.answer_callback(callback.callback_id, notification=notification, message=message)
            self._answered = True
        except MaxAPIError as exc:
            log.warning("Не удалось ответить на callback: %s", exc)

    async def send_file(
        self,
        filename: str,
        data: bytes,
        caption: str = "",
        keyboard: Keyboard | None = None,
        chat_id: int | None = None,
    ) -> dict[str, Any] | None:
        """Отправляет файл в текущий чат."""
        target = chat_id if chat_id is not None else self.chat_id
        try:
            return await self.client.send_file(
                filename=filename,
                data=data,
                caption=caption,
                chat_id=target,
                user_id=None if target else self.user_id,
                keyboard=keyboard.buttons() if keyboard is not None else None,
            )
        except MaxAPIError as exc:
            log.error("Не удалось отправить файл %s: %s", filename, exc)
            await self.reply(f"Не удалось отправить файл: {exc}")
            return None

    async def typing(self) -> None:
        """Показывает «печатает…»."""
        if self.chat_id:
            try:
                await self.client.send_action(self.chat_id, "typing_on")
            except MaxAPIError:
                pass

    # --- роли ---

    async def is_admin(self, user_id: int | None = None) -> bool:
        """Админ ли пользователь: настройки → админы чата → личный диалог."""
        target = user_id if user_id is not None else self.user_id
        if target and self.settings.is_admin_override(target):
            return True
        if self.message and self.message.is_dialog:
            return True
        if not self.chat_id:
            return False
        admins = await self.client.get_admins(self.chat_id)
        admin_ids = {int(a.get("user_id") or 0) for a in admins if isinstance(a, dict)}
        return target in admin_ids

    # --- состояния ---

    async def state(self) -> tuple[str, dict] | None:
        if not self.chat_id:
            return None
        return await self.app.states.get(self.chat_id, self.user_id)

    async def state_name(self) -> str:
        current = await self.state()
        return current[0] if current else ""

    async def state_data(self) -> dict:
        current = await self.state()
        return current[1] if current else {}

    async def set_state(self, name: str, **data: Any) -> None:
        if self.chat_id:
            await self.app.states.set(self.chat_id, self.user_id, name, dict(data))

    async def clear_state(self) -> None:
        if self.chat_id:
            await self.app.states.clear(self.chat_id, self.user_id)

    # --- служебное ---

    async def remember_user(self) -> None:
        """Сохраняет пользователя в БД (нужно для @упоминаний и regex-профилей)."""
        user = self.user
        if user is None or self.chat_id is None:
            return
        await self.app.users.remember(
            chat_id=self.chat_id,
            user_id=user.user_id,
            username=user.username,
            first_name=user.first_name,
            last_name=user.last_name,
            is_bot=user.is_bot,
        )

    async def notify_error(self) -> None:
        """Сообщает пользователю о внутренней ошибке, не раскрывая деталей."""
        try:
            await self.reply("Не получилось обработать запрос. Попробуйте ещё раз или напишите /help.")
        except Exception:  # pragma: no cover
            pass

    async def finish(self) -> None:
        """Гасит «крутилку» у кнопки, если модуль сам не ответил."""
        if self.callback is not None and not self._answered:
            try:
                await self.client.answer_callback(self.callback.callback_id)
                self._answered = True
            except MaxAPIError:
                pass

    def __repr__(self) -> str:  # pragma: no cover
        return f"Context({self.update_type}, chat={self.chat_id}, user={self.user_id})"
