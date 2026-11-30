"""Типы событий MAX и их разбор.

MAX присылает «плоский» Update с полем update_type. Здесь он превращается
в объекты с удобными свойствами, чтобы модули не лазили в сырой JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class UserRef:
    """Пользователь или бот."""

    user_id: int = 0
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    is_bot: bool = False
    name: str | None = None

    @property
    def display_name(self) -> str:
        parts = [p for p in (self.first_name, self.last_name) if p]
        return " ".join(parts) or self.username or self.name or str(self.user_id)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "UserRef":
        data = data or {}
        return cls(
            user_id=int(data.get("user_id") or 0),
            first_name=data.get("first_name"),
            last_name=data.get("last_name"),
            username=data.get("username"),
            is_bot=bool(data.get("is_bot")),
            name=data.get("name"),
        )


@dataclass(slots=True)
class Message:
    """Сообщение MAX."""

    mid: str = ""
    seq: int = 0
    text: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    sender: UserRef | None = None
    recipient: dict[str, Any] = field(default_factory=dict)
    timestamp: int = 0
    link: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def chat_id(self) -> int | None:
        value = self.recipient.get("chat_id")
        return int(value) if value is not None else None

    @property
    def chat_type(self) -> str:
        return str(self.recipient.get("chat_type") or "")

    @property
    def is_dialog(self) -> bool:
        return self.chat_type == "dialog"

    @property
    def is_from_bot(self) -> bool:
        return bool(self.sender and self.sender.is_bot)

    def attachment_types(self) -> list[str]:
        return [str(a.get("type")) for a in self.attachments if isinstance(a, dict)]

    def find_attachment(self, kind: str) -> dict[str, Any] | None:
        for attachment in self.attachments:
            if isinstance(attachment, dict) and attachment.get("type") == kind:
                return attachment
        return None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Message":
        data = data or {}
        body = data.get("body") or {}
        return cls(
            mid=str(body.get("mid") or data.get("mid") or ""),
            seq=int(body.get("seq") or 0),
            text=str(body.get("text") or ""),
            attachments=list(body.get("attachments") or []),
            sender=UserRef.from_dict(data.get("sender")) if data.get("sender") else None,
            recipient=dict(data.get("recipient") or {}),
            timestamp=int(data.get("timestamp") or 0),
            link=data.get("link"),
            raw=data,
        )


@dataclass(slots=True)
class Callback:
    """Нажатие inline-кнопки."""

    callback_id: str = ""
    payload: str = ""
    user: UserRef | None = None
    timestamp: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Callback":
        data = data or {}
        return cls(
            callback_id=str(data.get("callback_id") or ""),
            payload=str(data.get("payload") or ""),
            user=UserRef.from_dict(data.get("user")) if data.get("user") else None,
            timestamp=int(data.get("timestamp") or 0),
        )


@dataclass(slots=True)
class Update:
    """Событие MAX в разобранном виде."""

    update_type: str = ""
    timestamp: int = 0
    chat_id: int | None = None
    user: UserRef | None = None
    message: Message | None = None
    callback: Callback | None = None
    payload: str | None = None
    is_channel: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.message.text if self.message else ""

    @property
    def from_user(self) -> UserRef | None:
        if self.callback and self.callback.user:
            return self.callback.user
        if self.message and self.message.sender:
            return self.message.sender
        return self.user

    @property
    def user_id(self) -> int:
        user = self.from_user
        return user.user_id if user else 0

    def __str__(self) -> str:  # pragma: no cover - для логов
        return f"Update({self.update_type}, chat={self.chat_id}, user={self.user_id})"


def parse_update(raw: dict[str, Any]) -> Update:
    """Разбирает один элемент updates[] в Update."""
    message = Message.from_dict(raw.get("message")) if raw.get("message") else None
    chat_id = raw.get("chat_id")
    if chat_id is None and message is not None:
        chat_id = message.chat_id
    callback = Callback.from_dict(raw.get("callback")) if raw.get("callback") else None

    # В message_created отдельного поля user нет — исполнитель события в sender.
    user = UserRef.from_dict(raw.get("user")) if raw.get("user") else None
    if user is None and message is not None and message.sender is not None:
        user = message.sender
    if user is None and callback is not None:
        user = callback.user

    return Update(
        update_type=str(raw.get("update_type") or ""),
        timestamp=int(raw.get("timestamp") or 0),
        chat_id=int(chat_id) if chat_id is not None else None,
        user=user,
        message=message,
        callback=callback,
        payload=raw.get("payload"),
        is_channel=bool(raw.get("is_channel")),
        raw=raw,
    )
