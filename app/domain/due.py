"""Разбор сроков на русском языке.

Поддерживаются: сегодня/завтра/послезавтра, «через N минут/часов/дней/недель»,
дни недели (полные и сокращённые), даты 25.11 / 25.11.2026 / 25 ноября,
время «в 16:00», «к 16:30», «16:00», «в 9 вечера», «до конца дня/недели».

Результат — Unix epoch в UTC. Часовой пояс задаётся при вызове (по умолчанию
Europe/Moscow), поэтому переход на летнее время не ломает сравнения в БД.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.domain.models import DueResult

DEFAULT_DUE_HOUR = 18  # если указана только дата — дедлайн в 18:00
DEFAULT_DUE_MINUTE = 0

_MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}

# Дни недели во всех падежах, которые встречаются в рабочих чатах:
# «до пятницы», «к среде», «в понедельник».
_WEEKDAY_FORMS: dict[str, int] = {}
for _day_index, _forms in enumerate(
    (
        ("понедельник", "понедельника", "понедельнику", "пн"),
        ("вторник", "вторника", "вторнику", "вт"),
        ("среда", "среду", "среды", "среде", "ср"),
        ("четверг", "четверга", "четвергу", "чт"),
        ("пятница", "пятницу", "пятницы", "пятнице", "пт"),
        ("суббота", "субботу", "субботы", "субботе", "сб"),
        ("воскресенье", "воскресенья", "воскресенью", "вс"),
    )
):
    for _form in _forms:
        _WEEKDAY_FORMS[_form] = _day_index

_WEEKDAYS = _WEEKDAY_FORMS  # обратная совместимость имени

_TIME_RE = re.compile(
    r"(?<!\d)(?:(?:в|к|до)\s+)?(\d{1,2})[:.](\d{2})(?!\d)"
    r"|(?<!\d)(?:(?:в|к|до)\s+)(\d{1,2})(?:\s*(утра|вечера|дня|ночи))?(?!\d)",
    re.IGNORECASE,
)

_REL_DAYS_RE = re.compile(
    r"\bчерез\s+(\d{1,2})\s*(минут|мин|час|часа|часов|день|дня|дней|недел|недели|недель)\w*",
    re.IGNORECASE,
)

_DAY_WORD_RE = re.compile(
    r"\b(сегодня|завтра|послезавтра|после\s+завтра)\b", re.IGNORECASE
)

_WEEKDAY_RE = re.compile(
    r"\b(?:до|к|ко|в|во)?\s*(" + "|".join(sorted(_WEEKDAY_FORMS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

_DATE_DOT_RE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?!\d)")
_DATE_TEXT_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\w*(?:\s+(\d{4}))?", re.IGNORECASE
)
_END_OF_RE = re.compile(r"\bдо\s+конца\s+(дня|недели|месяца)\b", re.IGNORECASE)


def _combine(day: datetime, hour: int, minute: int) -> datetime:
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _safe_month(month: int) -> int:
    return min(max(month, 1), 12)


def _parse_time(text: str) -> tuple[int, int, tuple[int, int]] | None:
    match = _TIME_RE.search(text)
    if not match:
        return None
    if match.group(2) is not None:
        hour, minute = int(match.group(1)), int(match.group(2))
    else:
        hour, minute = int(match.group(3)), 0
        suffix = (match.group(4) or "").lower()
        if suffix in {"вечера", "дня"} and hour < 12:
            hour += 12
        if suffix == "ночи" and hour == 12:
            hour = 0
    if hour > 23 or minute > 59:
        return None
    return hour, minute, match.span()


def parse_due(text: str, tz_name: str = "Europe/Moscow", now: datetime | None = None) -> DueResult:
    """Ищет срок в тексте сообщения."""
    if not text:
        return DueResult()

    tz = ZoneInfo(tz_name)
    current = (now.astimezone(tz) if now else datetime.now(tz))
    base_day = current.replace(hour=0, minute=0, second=0, microsecond=0)

    time_part = _parse_time(text)
    date_day: datetime | None = None
    matched_spans: list[tuple[int, int]] = []
    explicit_date = False  # дата названа явно (25.11 / 25 ноября) — не переносим её

    # 1) «сегодня / завтра / послезавтра»
    day_word = _DAY_WORD_RE.search(text)
    if day_word:
        word = day_word.group(1).lower().replace("  ", " ")
        offset = {"сегодня": 0, "завтра": 1, "послезавтра": 2, "после завтра": 2}[word]
        date_day = base_day + timedelta(days=offset)
        matched_spans.append(day_word.span())

    # 2) «через N минут/часов/дней/недель»
    rel = _REL_DAYS_RE.search(text)
    if rel and date_day is None:
        amount = int(rel.group(1))
        unit = rel.group(2).lower()
        if unit.startswith(("минут", "мин")):
            target = current + timedelta(minutes=amount)
            return DueResult(
                ts=int(target.timestamp()),
                text=rel.group(0),
                span=rel.span(),
                has_time=True,
            )
        if unit.startswith("час"):
            target = current + timedelta(hours=amount)
            return DueResult(
                ts=int(target.timestamp()),
                text=rel.group(0),
                span=rel.span(),
                has_time=True,
            )
        if unit.startswith("недел"):
            date_day = base_day + timedelta(weeks=amount)
        else:
            date_day = base_day + timedelta(days=amount)
        matched_spans.append(rel.span())

    # 3) дата вида 25.11 / 25.11.2026
    date_dot = _DATE_DOT_RE.search(text)
    if date_dot and date_day is None:
        day, month = int(date_dot.group(1)), int(date_dot.group(2))
        year_raw = date_dot.group(3)
        year = current.year
        if year_raw:
            year = int(year_raw)
            if year < 100:
                year += 2000
        if 1 <= day <= 31 and 1 <= month <= 12:
            candidate = datetime(year, _safe_month(month), day, tzinfo=tz)
            # Год не указан: переносим на следующий только если дата давно прошла
            if not year_raw and candidate.date() < current.date() - timedelta(days=60):
                candidate = candidate.replace(year=year + 1)
            date_day = candidate.replace(hour=0, minute=0)
            explicit_date = True
            matched_spans.append(date_dot.span())

    # 4) дата вида «25 ноября»
    date_text = _DATE_TEXT_RE.search(text)
    if date_text and date_day is None:
        day = int(date_text.group(1))
        month_word = date_text.group(2).lower()
        month = _MONTHS.get(month_word, 0)
        year = int(date_text.group(3)) if date_text.group(3) else current.year
        if month and 1 <= day <= 31:
            candidate = datetime(year, month, day, tzinfo=tz)
            if not date_text.group(3) and candidate.date() < current.date() - timedelta(days=60):
                candidate = candidate.replace(year=year + 1)
            date_day = candidate.replace(hour=0, minute=0)
            explicit_date = True
            matched_spans.append(date_text.span())

    # 5) день недели
    if date_day is None:
        weekday_match = _WEEKDAY_RE.search(text)
        if weekday_match:
            target = _WEEKDAYS[weekday_match.group(1).lower()]
            ahead = (target - base_day.weekday()) % 7
            date_day = base_day + timedelta(days=ahead)
            matched_spans.append(weekday_match.span())

    # 6) «до конца дня/недели/месяца»
    end_of = _END_OF_RE.search(text)
    if end_of and date_day is None:
        unit = end_of.group(1).lower()
        if unit == "дня":
            target = _combine(base_day, 23, 59)
        elif unit == "недели":
            ahead = (6 - base_day.weekday()) % 7
            target = _combine(base_day + timedelta(days=ahead), 23, 59)
        else:
            month_end = (base_day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            target = _combine(month_end, 23, 59)
        return DueResult(ts=int(target.timestamp()), text=end_of.group(0), span=end_of.span(), has_time=True)

    # --- сборка результата ---
    if date_day is None and time_part is None:
        return DueResult()

    if date_day is None:
        # указано только время → сегодня, а если уже прошло — завтра
        hour, minute, _ = time_part  # type: ignore[misc]
        target = _combine(current, hour, minute)
        if target <= current:
            target += timedelta(days=1)
        return DueResult(ts=int(target.timestamp()), text=time_part[0] and text[time_part[2][0]:time_part[2][1]], span=time_part[2], has_time=True)  # type: ignore[index]

    if time_part is not None:
        hour, minute, time_span = time_part
        target = _combine(date_day, hour, minute)
        if target <= current:
            # «в пятницу в 10:00», а уже вечер пятницы — переносим на неделю
            target += timedelta(days=7) if date_day.date() == current.date() else timedelta(0)
        matched_spans.append(time_span)
        has_time = True
    else:
        target = _combine(date_day, DEFAULT_DUE_HOUR, DEFAULT_DUE_MINUTE)
        has_time = False

    if target <= current and date_day.date() <= current.date() and not has_time and not explicit_date:
        # относительный срок («сегодня») уже прошёл — считаем на завтра;
        # явно названную дату не двигаем, чтобы не переписывать смысл
        target += timedelta(days=1)

    start = min(span[0] for span in matched_spans) if matched_spans else 0
    end = max(span[1] for span in matched_spans) if matched_spans else 0
    span = (start, end) if matched_spans else None

    return DueResult(ts=int(target.timestamp()), text=text[span[0]:span[1]] if span else None, span=span, has_time=has_time)
