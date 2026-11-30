"""Клавиатуры MAX.

MAX ожидает вложение вида:
    {"type": "inline_keyboard", "payload": {"buttons": [[{...}]]}}
Ограничения: до 30 рядов, до 7 кнопок в ряду (3 для link/open_app/contact/geo).
Строка payload кнопки — до 1024 символов.
"""

from __future__ import annotations

from typing import Any, Iterable

MAX_ROWS = 30
MAX_BUTTONS_PER_ROW = 7

# Разделитель в payload: "module:action:arg1:arg2"
SEP = ":"


def payload(module: str, action: str, *args: str | int) -> str:
    """Собирает payload кнопки: модуль, действие и аргументы."""
    parts = [module, action, *(str(a) for a in args)]
    return SEP.join(parts)[:1024]


def parse_payload(raw: str) -> tuple[str, str, list[str]]:
    """Разбирает payload кнопки на (модуль, действие, аргументы)."""
    parts = (raw or "").split(SEP)
    if len(parts) < 2:
        return "", parts[0] if parts else "", []
    return parts[0], parts[1], parts[2:]


def callback_button(text: str, data: str) -> dict[str, Any]:
    return {"type": "callback", "text": text[:128], "payload": data[:1024]}


def link_button(text: str, url: str) -> dict[str, Any]:
    return {"type": "link", "text": text[:128], "url": url[:2048]}


def message_button(text: str, text_to_send: str) -> dict[str, Any]:
    return {"type": "message", "text": text[:128], "payload": text_to_send[:1024]}


class Keyboard:
    """Построитель inline-клавиатуры."""

    def __init__(self) -> None:
        self._rows: list[list[dict[str, Any]]] = []

    def row(self, *buttons: dict[str, Any]) -> "Keyboard":
        if not buttons:
            return self
        if len(self._rows) >= MAX_ROWS:
            return self
        self._rows.append(list(buttons[:MAX_BUTTONS_PER_ROW]))
        return self

    def add(self, button: dict[str, Any]) -> "Keyboard":
        """Добавляет кнопку в последний ряд (или создаёт ряд)."""
        if not self._rows or len(self._rows[-1]) >= MAX_BUTTONS_PER_ROW:
            return self.row(button)
        self._rows[-1].append(button)
        return self

    def extend(self, rows: Iterable[Iterable[dict[str, Any]]]) -> "Keyboard":
        for row in rows:
            self.row(*row)
        return self

    @property
    def is_empty(self) -> bool:
        return not self._rows

    def buttons(self) -> list[list[dict[str, Any]]]:
        return [row[:] for row in self._rows]

    def to_attachment(self) -> dict[str, Any] | None:
        if not self._rows:
            return None
        return {"type": "inline_keyboard", "payload": {"buttons": self.buttons()}}

    def to_attachments(self) -> list[dict[str, Any]]:
        attachment = self.to_attachment()
        return [attachment] if attachment else []


def keyboard(*rows: Iterable[dict[str, Any]]) -> Keyboard:
    kb = Keyboard()
    for row in rows:
        kb.row(*row)
    return kb


def attachments(text: str = "", kb: Keyboard | None = None) -> list[dict[str, Any]]:
    """Готовый список attachments для send_message."""
    result: list[dict[str, Any]] = []
    if kb is not None:
        result.extend(kb.to_attachments())
    return result
