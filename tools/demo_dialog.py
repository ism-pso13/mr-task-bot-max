"""Демонстрация полного диалога с ботом на фейковом MAX.

Показывает, что бот делает «из коробки»: понимает задачу из сообщения,
показывает черновик с кнопками, создаёт задачу после подтверждения,
ведёт список, статистику и выгружает протокол.
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from mock_max_server import MockMaxServer, make_callback_update, make_message_update  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.core.app import BotApp  # noqa: E402
from app.platforms.max.client import MaxClient  # noqa: E402
from app.platforms.max.types import parse_update  # noqa: E402


def rule(title: str) -> None:
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


async def main() -> None:
    server = MockMaxServer()
    base_url = await server.start()

    settings = load_settings()
    settings.db_path = ROOT / "var" / "demo.db"
    settings.db_path.unlink(missing_ok=True)
    settings.token = ""
    settings.llm_provider = "none"
    settings.plugins_dir = ROOT / "plugins"
    settings.quiet_from = 0
    settings.quiet_to = 0

    client = MaxClient(token="demo-token", base_url=base_url, timeout=5)
    app = BotApp(settings, client=client)
    await app.startup()
    print("Модули:", ", ".join(app.loader.loaded))

    async def user_says(text: str, user_id: int = 1, name: str = "Иван", mid: str = "m1") -> None:
        print(f"\n👤 {name}: {text}")
        before = len(server.sent_messages)
        await app.handle_update(
            parse_update(make_message_update(text, chat_id=100, user_id=user_id, first_name=name, mid=mid))
        )
        for message in server.sent_messages[before:]:
            print("🤖 " + (message["text"] or "").replace("\n", "\n   "))
            for attachment in message.get("attachments") or []:
                if attachment["type"] == "inline_keyboard":
                    rows = attachment["payload"]["buttons"]
                    print("   [кнопки] " + " | ".join(b["text"] for row in rows for b in row))
                elif attachment["type"] == "file":
                    print("   [файл отправлен]")

    async def press(payload: str, user_id: int = 1, name: str = "Иван") -> None:
        print(f"\n👤 {name}: нажимает кнопку «{payload}»")
        before_answers = len(server.answers)
        before_edits = len(server.edited_messages)
        await app.handle_update(
            parse_update(make_callback_update(payload, chat_id=100, user_id=user_id, first_name=name))
        )
        for answer in server.answers[before_answers:]:
            if answer.get("notification"):
                print(f"   [всплывающее] {answer['notification']}")
        for edit in server.edited_messages[before_edits:]:
            print("🤖 (изменено) " + (edit.get("text") or "").replace("\n", "\n   "))

    rule("1. Сообщение похоже на задачу")
    await user_says("@Иван завтра в 16:00 пришли отчёт по продажам", mid="m1")

    rule("2. Подтверждение черновика кнопкой")
    draft = (await app.drafts.list_by_status(100, "PENDING"))[0]
    await press(f"tasks:approve:{draft.id}")

    rule("3. Ещё одна задача — от другого участника (нужно одобрение админа)")
    await user_says("@Иван до пятницы согласовать смету", user_id=2, name="Пётр", mid="m2")
    waiting = (await app.drafts.list_by_status(100, "WAIT_ADMIN"))[0]
    await press(f"tasks:approve:{waiting.id}", user_id=2, name="Пётр")
    await press(f"tasks:approve:{waiting.id}", user_id=1, name="Иван")

    rule("4. Список задач чата")
    await user_says("/all", mid="m3")

    rule("5. Статистика")
    await user_says("/stats", mid="m4")

    rule("6. Протокол в XLSX")
    await user_says("/protocol", mid="m5")
    print(f"   [загрузок файла: {len(server.uploads)}]")

    rule("7. Повторяющаяся задача: «каждый день»")
    await user_says("@Иван каждый день в 9:00 присылать сводку", mid="m7")
    repeat_draft = (await app.drafts.list_by_status(100, "PENDING"))
    if repeat_draft:
        await press(f"tasks:approve:{repeat_draft[0].id}")
        daily_task = [t for t in await app.tasks.list_tasks(100) if t.repeat_rule][0]
        print(f"   повтор у задачи #{daily_task.id}: {daily_task.repeat_rule}")
        await press(f"tasks:done:{daily_task.id}")
        follow_up = [t for t in await app.tasks.list_tasks(100) if t.parent_id == daily_task.id]
        if follow_up:
            print(f"   создана следующая задача #{follow_up[0].id}")

    rule("8. Не задача — бот молчит")
    await user_says("доброе утро, коллеги", mid="m8")
    print("   (сообщений от бота нет)")

    print("\nИтог: задач в базе:", len(await app.tasks.list_tasks(100, status=None)))

    await app.shutdown()
    await server.stop()


if __name__ == "__main__":
    asyncio.run(main())
