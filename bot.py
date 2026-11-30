"""Точка входа: python bot.py

Режимы:
  python bot.py            — обычный запуск (long polling или webhook по .env)
  python bot.py --check    — самопроверка конфигурации без подключения к MAX
  python bot.py --version  — версия
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import __version__  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.core.app import BotApp  # noqa: E402
from app.logging_setup import setup_logging  # noqa: E402

log = logging.getLogger("bot")


async def check() -> int:
    """Самопроверка: конфиг, БД, модули, LLM — без обращения к MAX."""
    settings = load_settings()
    setup_logging(settings.log_level)
    app = BotApp(settings)
    problems = 0

    print(f"Версия бота: {__version__}")
    print(f"Токен MAX: {'задан' if settings.token else 'НЕ задан (работает только mock)'}")
    print(f"Транспорт: {settings.transport}")
    print(f"БД: {settings.db_path}")
    resolved = settings.resolve_llm()
    print(f"LLM: {resolved['provider']} | модель: {resolved['model'] or '—'} | URL: {resolved['base_url'] or '—'}")
    print(
        "Зрение (Yandex Vision OCR): "
        + ("готово" if settings.vision_ready else "выключено — нет YC_API_KEY/YC_FOLDER_ID")
        + f" | {settings.vision_ocr_endpoint}"
    )

    await app.db.connect()
    await app.loader.load_all()
    print(f"Модули загружены: {', '.join(app.loader.loaded) or 'нет'}")
    if app.loader.failed:
        problems += len(app.loader.failed)
        print(f"Ошибки модулей: {app.loader.failed}")
    print(f"Команды в меню: {', '.join('/' + c['name'] for c in app.loader.commands())}")

    ok, note = await app.llm.health()
    print(f"LLM проверка: {'ok' if ok else 'ошибка'} — {note}")
    if not ok:
        problems += 1

    await app.shutdown()
    print("Самопроверка завершена:", "есть замечания" if problems else "всё в порядке")
    return 1 if problems else 0


async def main() -> int:
    settings = load_settings()
    setup_logging(settings.log_level, settings.db_path.parent / "bot.log")
    app = BotApp(settings)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, app.stop)
        except NotImplementedError:  # Windows
            signal.signal(sig, lambda *_: app.stop())

    try:
        await app.run()
    except asyncio.CancelledError:
        pass
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MR Task Bot для мессенджера MAX")
    parser.add_argument("--check", action="store_true", help="самопроверка без подключения к MAX")
    parser.add_argument("--version", action="store_true", help="версия бота")
    args = parser.parse_args()

    if args.version:
        print(f"MR Task Bot {__version__}")
        sys.exit(0)

    if args.check:
        sys.exit(asyncio.run(check()))

    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("Остановлено пользователем")
        sys.exit(0)
