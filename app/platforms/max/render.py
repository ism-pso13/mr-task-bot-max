"""Разметка и форматирование для MAX.

MAX понимает markdown-подмножество (**жирный**, *курсив*, `код`, ++подчёркнутый++,
~~зачёркнутый~~, > цитата, # заголовок, ссылки) либо HTML.
По умолчанию используем markdown и экранируем пользовательский текст, чтобы
он не ломал разметку.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

_MD_SPECIALS = ("*", "_", "`", "~~", "++", "^^")


def escape_md(text: str) -> str:
    """Экранирует символы разметки в пользовательском тексте."""
    result = str(text or "")
    for char in ("*", "_", "`"):
        result = result.replace(char, "\\" + char)
    return result


def bold(text: str) -> str:
    return f"**{text}**"


def code(text: str) -> str:
    return f"`{text}`"


def format_dt(ts: int | None, tz_name: str = "Europe/Moscow", with_time: bool = True) -> str:
    """Человекочитаемая дата: «сегодня 16:00», «пт 28.11 10:00»."""
    if not ts:
        return "без срока"
    tz = ZoneInfo(tz_name)
    moment = datetime.fromtimestamp(ts, tz)
    now = datetime.now(tz)
    days = (moment.date() - now.date()).days
    if days == 0:
        prefix = "сегодня"
    elif days == 1:
        prefix = "завтра"
    elif days == -1:
        prefix = "вчера"
    elif 0 < days < 7:
        prefix = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"][moment.weekday()]
    else:
        prefix = moment.strftime("%d.%m.%Y")
    return f"{prefix} {moment:%H:%M}" if with_time else prefix


def plural(count: int, one: str, few: str, many: str) -> str:
    """Русское склонение: 1 задача, 2 задачи, 5 задач."""
    count = abs(int(count))
    if count % 10 == 1 and count % 100 != 11:
        return one
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return few
    return many
