"""Проверка повторов: разбор правил и расчёт следующей даты."""

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.domain import parse_due, parse_repeat  # noqa: E402
from app.domain.repeat import RepeatRule, next_occurrence  # noqa: E402

MSK = ZoneInfo("Europe/Moscow")
now = datetime(2026, 11, 26, 10, 0, tzinfo=MSK)  # четверг

print("=== Разбор правил ===")
for text in [
    "каждый день",
    "ежедневно",
    "каждую пятницу",
    "по понедельникам",
    "каждую неделю",
    "каждый месяц",
    "каждые 3 дня",
    "каждые 2 недели",
    "просто задача",
]:
    rule = parse_repeat(text)
    encoded = rule.encode() if rule else "—"
    decoded = RepeatRule.decode(encoded) if rule else None
    print(f"{text!r:28} -> {encoded:18} {decoded.describe() if decoded else ''}")

print("\n=== Следующая дата (база — четверг 26.11 10:00) ===")
base = int(now.timestamp())
for encoded in ["daily", "weekly:4", "monthly", "interval:3:day", "interval:2:week"]:
    rule = RepeatRule.decode(encoded)
    assert rule is not None
    nxt = next_occurrence(base, rule, "Europe/Moscow")
    print(f"{encoded:16} {rule.describe():28} -> {datetime.fromtimestamp(nxt, MSK):%d.%m.%Y %H:%M}")

print("\n=== Сообщение целиком ===")
text = "@Иван каждый день в 9:00 присылать сводку"
cand = parse_due(text, "Europe/Moscow", now)
from app.domain import extract_candidate  # noqa: E402

candidate = extract_candidate(text, "Europe/Moscow")
print("title:", repr(candidate.title))
print("due:", datetime.fromtimestamp(candidate.due.ts, MSK) if candidate.due.ts else None)
print("repeat:", candidate.repeat.encode() if candidate.repeat else None)
print("is_task:", candidate.is_task, "conf:", candidate.confidence)
