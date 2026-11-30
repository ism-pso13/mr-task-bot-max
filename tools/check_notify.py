"""Проверка личных напоминаний: доставка в ЛС и откат в чат."""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from mock_max_server import MockMaxServer  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.core.app import BotApp  # noqa: E402
from app.platforms.max.client import MaxClient  # noqa: E402


async def main() -> None:
    server = MockMaxServer()
    base_url = await server.start()

    settings = load_settings()
    settings.db_path = ROOT / "var" / "notify.db"
    settings.db_path.unlink(missing_ok=True)
    settings.token = ""
    settings.plugins_dir = ROOT / "plugins"
    settings.dm_reminders = True
    settings.dm_fallback_to_chat = True

    client = MaxClient(token="demo", base_url=base_url, timeout=5)
    app = BotApp(settings, client=client)
    await app.startup()

    await app.users.remember(chat_id=100, user_id=1, first_name="Иван", username="ivan")
    task_id = await app.tasks.create(
        chat_id=100, author_id=1, title="Прислать отчёт", assignee_id=1, due_ts=None
    )
    task = await app.tasks.get(task_id)
    assert task is not None

    print("1) ЛС доступна:")
    where = await app.notify.notify_assignee(task, "⏰ Скоро срок: Прислать отчёт")
    print("   доставлено:", where)
    print("   последнее сообщение:", server.sent_messages[-1]["user_id"], "/ chat:", server.sent_messages[-1]["chat_id"])

    print("\n2) ЛС недоступна (MAX вернёт 403):")
    server.fail_user_ids = {1}
    await app.users.set_dm_ok(100, 1, True)
    before = len(server.sent_messages)
    where = await app.notify.notify_assignee(task, "⏰ Скоро срок: Прислать отчёт")
    print("   доставлено:", where)
    for message in server.sent_messages[before:]:
        print("   ушло в чат:", message["chat_id"], "| текст:", (message["text"] or "")[:40])
    print("   флаг dm_ok теперь:", await app.users.get_dm_ok(100, 1))

    print("\n3) Следующая попытка сразу идёт в чат, без лишнего запроса:")
    before = len(server.sent_messages)
    where = await app.notify.notify_assignee(task, "⏰ Повторное напоминание")
    print("   доставлено:", where, "| сообщений:", len(server.sent_messages) - before)

    print("\n4) Настройки чата отключают личные напоминания:")
    await app.chat_settings.set(100, dm_reminders=False)
    await app.users.set_dm_ok(100, 1, True)
    where = await app.notify.notify_assignee(task, "⏰ Напоминание при выключенных ЛС")
    print("   доставлено:", where)

    print("\n5) Статистика доступности ЛС:", await app.notify.stats())

    await app.shutdown()
    await server.stop()


asyncio.run(main())
