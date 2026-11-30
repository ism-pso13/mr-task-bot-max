"""Проверка реальной LLM: доступность модели и качество разбора задач.

Ключ не печатается. Скрипт делает настоящие сетевые запросы к провайдеру
из .env — запускайте осознанно, это расходует токены.
"""

import asyncio
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.llm import build_provider  # noqa: E402

SAMPLES = [
    "@Иван завтра в 16:00 пришли отчёт по продажам",
    "Иван, до пятницы согласуй смету с подрядчиком",
    "доброе утро, коллеги, как дела?",
    "каждый день в 9:00 присылать сводку по заявкам",
    "скинь презентацию, которую мы обсуждали",
]


async def main() -> None:
    settings = load_settings()
    resolved = settings.resolve_llm()
    print(f"Провайдер: {resolved['provider']}")
    print(f"Модель:   {resolved['model'] or '—'}")
    print(f"URL:      {resolved['base_url'] or '—'}")
    print(f"Ключ:     {'задан' if resolved['api_key'] else 'НЕ задан'}")
    print()

    provider = build_provider(settings)
    ok, note = await provider.health()
    print(f"Доступность: {'ok' if ok else 'ОШИБКА'} — {note}")
    if not ok:
        await provider.close()
        return

    tz = settings.timezone
    now_iso = datetime.now(ZoneInfo(tz)).isoformat(timespec="minutes")
    print(f"\nВремя для модели: {now_iso} ({tz})\n")

    for text in SAMPLES:
        result = await provider.extract_task(text, now_iso, tz)
        print(f"«{text}»")
        if result is None:
            print("  LLM не ответила (останутся эвристики)\n")
            continue
        print(f"  is_task={result.is_task} confidence={result.confidence:.2f}")
        print(f"  title={result.title!r}")
        print(f"  assignee={result.assignee!r} due_text={result.due_text!r}\n")

    await provider.close()


asyncio.run(main())
