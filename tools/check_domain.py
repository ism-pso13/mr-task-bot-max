"""Быстрая проверка доменной логики (запускается вручную, не pytest)."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import load_settings
from app.domain import extract_candidate, parse_due

settings = load_settings()
print("LLM:", settings.resolve_llm())

MSK = ZoneInfo("Europe/Moscow")
now = datetime(2026, 11, 26, 10, 0, tzinfo=MSK)  # четверг, 10:00

samples = [
    "@Иван завтра в 16:00 прислать фото",
    "@Иван до пятницы сделать отчет",
    "завтра в 9 утра проверить почту",
    "25.11 согласовать смету",
    "через 2 дня позвонить клиенту",
    "к 16:30 отправить письмо",
    "в пятницу в 10:00 сдать отчёт",
    "до конца недели подписать договор",
    "как дела?",
]

for text in samples:
    due = parse_due(text, "Europe/Moscow", now)
    cand = extract_candidate(text, "Europe/Moscow")
    due_str = datetime.fromtimestamp(due.ts, MSK).strftime("%d.%m %H:%M") if due.ts else "—"
    print(f"{text!r:45} due={due_str:12} conf={cand.confidence:.2f} title={cand.title!r}")
