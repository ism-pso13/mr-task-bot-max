"""Повторяющиеся задачи: разбор правила и расчёт следующего срока.

Правило хранится в БД компактной строкой:
    daily                  — каждый день
    weekly:0               — каждую неделю в понедельник (0 = пн)
    monthly                — каждый месяц в то же число
    interval:3:day         — каждые 3 дня
    interval:2:week        — каждые 2 недели
    interval:1:month       — раз в месяц

Так строка читается в базе глазами, не требует JSON и легко расширяется.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_WEEKDAY_NAMES = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
_WEEKDAY_NAMES_ACC = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]

_WEEKDAY_FORMS: dict[str, int] = {}
for _index, _forms in enumerate(
    (
        ("понедельник", "понедельника", "понедельникам", "понедельники"),
        ("вторник", "вторника", "вторникам", "вторники"),
        ("среда", "среду", "средам", "среды"),
        ("четверг", "четверга", "четвергам", "четверги"),
        ("пятница", "пятницу", "пятницам", "пятницы"),
        ("суббота", "субботу", "субботам", "субботы"),
        ("воскресенье", "воскресенья", "воскресеньям", "воскресенья"),
    )
):
    for _form in _forms:
        _WEEKDAY_FORMS[_form] = _index

_WEEKDAY_ALT = "|".join(sorted(_WEEKDAY_FORMS, key=len, reverse=True))

# «каждую пятницу», «по понедельникам», «каждый вторник»
_WEEKLY_RE = re.compile(
    rf"\b(?:кажд\w*|по)\s+(?:кажд\w*\s+)?({_WEEKDAY_ALT})\b", re.IGNORECASE
)
_DAILY_RE = re.compile(
    r"\b(?:каждый\s+день|ежедневно|каждодневно|раз\s+в\s+день|каждый\s+рабочий\s+день)\b",
    re.IGNORECASE,
)
_WEEKLY_PLAIN_RE = re.compile(
    r"\b(?:каждую\s+неделю|еженедельно|раз\s+в\s+неделю|каждую\s+неделю)\b", re.IGNORECASE
)
_MONTHLY_RE = re.compile(
    r"\b(?:каждый\s+месяц|ежемесячно|раз\s+в\s+месяц)\b", re.IGNORECASE
)
_INTERVAL_RE = re.compile(
    r"\b(?:каждые|каждый|раз\s+в)\s+(\d{1,2})\s*(день|дня|дней|недел\w*|месяц\w*)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class RepeatRule:
    """Правило повторения задачи."""

    kind: str                      # daily | weekly | monthly | interval
    weekday: int | None = None     # 0 = понедельник
    interval: int = 1
    unit: str = "day"              # day | week | month
    span: tuple[int, int] | None = None  # где правило было в тексте

    # --- сериализация ---

    def encode(self) -> str:
        if self.kind == "weekly":
            return f"weekly:{self.weekday if self.weekday is not None else 0}"
        if self.kind == "interval":
            return f"interval:{self.interval}:{self.unit}"
        return self.kind

    @classmethod
    def decode(cls, raw: str | None) -> "RepeatRule | None":
        if not raw:
            return None
        parts = raw.split(":")
        kind = parts[0]
        if kind == "daily":
            return cls("daily")
        if kind == "monthly":
            return cls("monthly")
        if kind == "weekly":
            weekday = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            return cls("weekly", weekday=weekday % 7)
        if kind == "interval" and len(parts) >= 3:
            try:
                return cls("interval", interval=max(int(parts[1]), 1), unit=parts[2])
            except ValueError:
                return None
        return None

    # --- человеческий текст ---

    def describe(self) -> str:
        if self.kind == "daily":
            return "каждый день"
        if self.kind == "weekly":
            index = self.weekday if self.weekday is not None else 0
            return f"каждую неделю ({_WEEKDAY_NAMES_ACC[index]})"
        if self.kind == "monthly":
            return "каждый месяц"
        if self.kind == "interval":
            if self.interval == 1:
                return {"day": "каждый день", "week": "каждую неделю", "month": "каждый месяц"}.get(
                    self.unit, "каждый день"
                )
            unit_text = {"day": "дн.", "week": "нед.", "month": "мес."}.get(self.unit, "дн.")
            return f"каждые {self.interval} {unit_text}"
        return "повтор"


def parse_repeat(text: str) -> RepeatRule | None:
    """Ищет правило повтора в тексте сообщения."""
    if not text:
        return None

    match = _INTERVAL_RE.search(text)
    if match:
        amount = max(int(match.group(1)), 1)
        unit_raw = match.group(2).lower()
        if unit_raw.startswith("недел"):
            unit = "week"
        elif unit_raw.startswith("месяц"):
            unit = "month"
        else:
            unit = "day"
        return RepeatRule("interval", interval=amount, unit=unit, span=match.span())

    match = _WEEKLY_RE.search(text)
    if match:
        weekday = _WEEKDAY_FORMS[match.group(1).lower()]
        return RepeatRule("weekly", weekday=weekday, span=match.span())

    match = _DAILY_RE.search(text)
    if match:
        return RepeatRule("daily", span=match.span())

    match = _WEEKLY_PLAIN_RE.search(text)
    if match:
        # «каждую неделю» — это тот же день недели через 7 дней, а не понедельник
        return RepeatRule("interval", interval=1, unit="week", span=match.span())

    match = _MONTHLY_RE.search(text)
    if match:
        return RepeatRule("monthly", span=match.span())

    return None


def _add_months(moment: datetime, months: int) -> datetime:
    """Прибавляет месяцы, аккуратно обращаясь с 31-м числом."""
    month_index = moment.month - 1 + months
    year = moment.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return moment.replace(year=year, month=month, day=min(moment.day, last_day))


def next_occurrence(base_ts: int | None, rule: RepeatRule, tz_name: str = "Europe/Moscow") -> int:
    """Возвращает срок следующего повторения (Unix epoch, UTC)."""
    tz = ZoneInfo(tz_name)
    moment = datetime.fromtimestamp(base_ts, tz) if base_ts else datetime.now(tz)

    if rule.kind == "daily":
        nxt = moment + timedelta(days=1)
    elif rule.kind == "weekly":
        # Ближайший нужный день недели: если сегодня он же — через неделю
        if rule.weekday is None:
            nxt = moment + timedelta(days=7)
        else:
            delta = (rule.weekday - moment.weekday()) % 7
            nxt = moment + timedelta(days=delta if delta else 7)
    elif rule.kind == "monthly":
        nxt = _add_months(moment, 1)
    elif rule.kind == "interval":
        amount = max(rule.interval, 1)
        if rule.unit == "week":
            nxt = moment + timedelta(weeks=amount)
        elif rule.unit == "month":
            nxt = _add_months(moment, amount)
        else:
            nxt = moment + timedelta(days=amount)
    else:
        nxt = moment + timedelta(days=1)

    # Если задача закрыта с опозданием, следующая всё равно должна быть в будущем.
    now = datetime.now(tz)
    guard = 0
    while nxt <= now and guard < 500:
        if rule.kind == "monthly":
            nxt = _add_months(nxt, 1)
        elif rule.kind == "interval" and rule.unit == "month":
            nxt = _add_months(nxt, max(rule.interval, 1))
        elif rule.kind == "interval" and rule.unit == "week":
            nxt = nxt + timedelta(weeks=max(rule.interval, 1))
        elif rule.kind == "interval":
            nxt = nxt + timedelta(days=max(rule.interval, 1))
        else:
            nxt = nxt + timedelta(days=7 if rule.kind == "weekly" else 1)
        guard += 1

    return int(nxt.timestamp())
