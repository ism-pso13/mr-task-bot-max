"""Проверка веб-админки: авторизация, страницы, действия."""

import asyncio
import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from mock_max_server import MockMaxServer  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.core.app import BotApp  # noqa: E402
from app.platforms.max.client import MaxClient  # noqa: E402


def auth(user: str = "admin", password: str = "secret") -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


async def main() -> None:
    server = MockMaxServer()
    base_url = await server.start()

    settings = load_settings()
    settings.db_path = ROOT / "var" / "admin.db"
    settings.db_path.unlink(missing_ok=True)
    settings.token = ""
    settings.plugins_dir = ROOT / "plugins"
    settings.admin_web_user = "admin"
    settings.admin_web_password = "secret"

    client = MaxClient(token="demo", base_url=base_url, timeout=5)
    app = BotApp(settings, client=client)
    await app.startup()

    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Проверить смету", assignee_id=1)
    draft_id = await app.drafts.create(
        chat_id=100, author_id=2, title="Согласовать договор", assignee_raw="Иван"
    )
    await app.tasks.set_repeat(task_id, "daily")

    from app.admin.web import AdminWeb

    admin = AdminWeb(app)
    test_server = TestServer(admin.build_app())

    async with TestClient(test_server) as http:
        print("1) Без авторизации:")
        response = await http.get("/")
        print("   статус:", response.status)

        print("2) Неверный пароль:")
        response = await http.get("/", headers=auth(password="wrong"))
        print("   статус:", response.status)

        print("3) Обзор с авторизацией:")
        response = await http.get("/", headers=auth())
        text = await response.text()
        print("   статус:", response.status, "| есть таблица задач:", "Проверить смету" in text or "Чаты" in text)

        print("4) Задачи:")
        response = await http.get("/tasks", headers=auth())
        text = await response.text()
        print("   статус:", response.status, "| задача в списке:", "Проверить смету" in text, "| повтор:", "🔁" in text)

        print("5) Черновики:")
        response = await http.get("/drafts", headers=auth())
        text = await response.text()
        print("   статус:", response.status, "| черновик в списке:", "Согласовать договор" in text)

        print("6) Модули:")
        response = await http.get("/modules", headers=auth())
        text = await response.text()
        print("   статус:", response.status, "| модуль tasks:", "tasks" in text)

        print("7) JSON health:")
        response = await http.get("/api/health", headers=auth())
        data = await response.json()
        print("   статус:", response.status, "| транспорт:", data["transport"], "| ЛС:", data["dm"])

        print("8) Одобрение черновика через админку:")
        response = await http.post(f"/actions/draft/{draft_id}/approve", headers=auth(), allow_redirects=False)
        print("   статус:", response.status, "| редирект:", response.headers.get("Location"))
        tasks = await app.tasks.list_tasks(100, status=None)
        print("   задач в базе:", len(tasks))

        print("9) Закрытие повторяющейся задачи (создаст следующую):")
        response = await http.post(f"/actions/task/{task_id}/close", headers=auth(), allow_redirects=False)
        print("   статус:", response.status, "| редирект:", response.headers.get("Location"))
        tasks = await app.tasks.list_tasks(100, status=None)
        print("   задач в базе:", len(tasks), "| есть следующая с повтором:",
              any(t.repeat_rule for t in tasks))

        print("10) Отмена задачи:")
        open_task = [t for t in tasks if t.status == "OPEN"][0]
        response = await http.post(f"/actions/task/{open_task.id}/cancel", headers=auth(), allow_redirects=False)
        print("   статус:", response.status)

    await app.shutdown()
    await server.stop()


asyncio.run(main())
