"""Сквозные тесты: сообщение → черновик → подтверждение → задача.

Работают без токена и без сети: вместо MAX — локальный фейковый сервер.
"""

from __future__ import annotations

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from app.db import DRAFT_PENDING, DRAFT_WAIT_ADMIN
from app.platforms.max.transport import WebhookTransport
from app.platforms.max.types import parse_update
from mock_max_server import make_callback_update, make_message_update


async def send_message(app, text: str, user_id: int = 1, first_name: str = "Иван", mid: str = "mid-1"):
    await app.handle_update(
        parse_update(make_message_update(text, chat_id=100, user_id=user_id, first_name=first_name, mid=mid))
    )


async def press(app, payload: str, user_id: int = 1, first_name: str = "Иван"):
    await app.handle_update(
        parse_update(make_callback_update(payload, chat_id=100, user_id=user_id, first_name=first_name))
    )


async def test_task_created_from_message(app, server):
    """Админ пишет задачу — появляется черновик с кнопками."""
    await send_message(app, "@Иван завтра в 16:00 пришли отчёт")

    drafts = await app.drafts.list_by_status(100, DRAFT_PENDING)
    assert len(drafts) == 1
    draft = drafts[0]
    assert "отчёт" in draft.title.lower() or "отчет" in draft.title.lower()
    assert draft.due_ts is not None
    assert draft.assignee_id == 1

    assert server.sent_messages, "бот должен предложить черновик"
    attachments = server.sent_messages[-1]["attachments"]
    assert attachments and attachments[0]["type"] == "inline_keyboard"
    buttons = attachments[0]["payload"]["buttons"]
    assert any("approve" in b["payload"] for row in buttons for b in row)


async def test_approve_creates_task(app, server):
    await send_message(app, "@Иван завтра в 16:00 пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]

    await press(app, f"tasks:approve:{draft.id}")

    tasks = await app.tasks.list_tasks(100)
    assert len(tasks) == 1
    assert tasks[0].assignee_id == 1
    assert tasks[0].draft_id == draft.id
    assert any("создана" in (m.get("text") or "").lower() for m in server.edited_messages)
    assert server.answers, "нажатие должно быть подтверждено"


async def test_non_admin_needs_approval(app, server):
    """Обычный участник создаёт только черновик, задача не появляется."""
    await send_message(app, "@Иван завтра в 16:00 пришли отчёт", user_id=2, first_name="Пётр")

    waiting = await app.drafts.list_by_status(100, DRAFT_WAIT_ADMIN)
    assert len(waiting) == 1

    await press(app, f"tasks:approve:{waiting[0].id}", user_id=2, first_name="Пётр")
    assert await app.tasks.list_tasks(100) == []
    assert any("администратор" in (a.get("notification") or "") for a in server.answers)


async def test_admin_approves_foreign_draft(app, server):
    await send_message(app, "@Иван завтра пришли отчёт", user_id=2, first_name="Пётр")
    draft = (await app.drafts.list_by_status(100, DRAFT_WAIT_ADMIN))[0]

    await press(app, f"tasks:approve:{draft.id}", user_id=1)
    tasks = await app.tasks.list_tasks(100)
    assert len(tasks) == 1


async def test_chatter_does_not_create_draft(app, server):
    await send_message(app, "доброе утро, коллеги")
    assert await app.drafts.list_by_status(100, DRAFT_PENDING) == []
    assert await app.drafts.list_by_status(100, DRAFT_WAIT_ADMIN) == []


async def test_duplicate_message_not_drafted_twice(app, server):
    await send_message(app, "@Иван завтра пришли отчёт", mid="mid-42")
    await send_message(app, "@Иван завтра пришли отчёт", mid="mid-42")
    assert len(await app.drafts.list_by_status(100, DRAFT_PENDING)) == 1


async def test_my_tasks_command(app, server):
    await send_message(app, "@Иван завтра пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]
    await press(app, f"tasks:approve:{draft.id}")

    await send_message(app, "/tasks")
    assert "Мои задачи" in (server.sent_messages[-1]["text"] or "")


async def test_done_button_closes_task(app, server):
    await send_message(app, "@Иван завтра пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]
    await press(app, f"tasks:approve:{draft.id}")
    task = (await app.tasks.list_tasks(100))[0]

    await press(app, f"tasks:done:{task.id}")
    closed = await app.tasks.get(task.id)
    assert closed is not None and closed.status == "DONE"


async def test_postpone_shifts_due(app, server):
    await send_message(app, "@Иван завтра пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]
    await press(app, f"tasks:approve:{draft.id}")
    task = (await app.tasks.list_tasks(100))[0]
    before = task.due_ts

    await press(app, f"tasks:postpone:{task.id}:2")
    updated = await app.tasks.get(task.id)
    assert updated is not None and updated.due_ts == before + 2 * 86400


async def test_due_editing_flow(app, server):
    """Кнопка «📅» → состояние ожидания → новый срок из текста."""
    await send_message(app, "@Иван завтра пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]

    await press(app, f"tasks:due:{draft.id}")
    assert await app.states.get(100, 1) is not None

    await send_message(app, "в пятницу в 10:00", mid="mid-2")
    updated = await app.drafts.get(draft.id)
    assert updated is not None and updated.due_ts is not None
    assert await app.states.get(100, 1) is None


async def test_help_and_ping(app, server):
    await send_message(app, "/help")
    assert "Команды" in (server.sent_messages[-1]["text"] or "")
    await send_message(app, "/ping")
    assert "Понг" in (server.sent_messages[-1]["text"] or "")


async def test_stats_command(app, server):
    await send_message(app, "@Иван завтра пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]
    await press(app, f"tasks:approve:{draft.id}")

    await send_message(app, "/stats")
    assert "Статистика" in (server.sent_messages[-1]["text"] or "")


async def test_protocol_export(app, server):
    await send_message(app, "@Иван завтра пришли отчёт")
    draft = (await app.drafts.list_by_status(100, DRAFT_PENDING))[0]
    await press(app, f"tasks:approve:{draft.id}")

    await send_message(app, "/protocol")
    assert server.uploads, "файл должен быть загружен в MAX"
    last = server.sent_messages[-1]
    types = [a["type"] for a in (last.get("attachments") or [])]
    assert "file" in types


async def test_unknown_command_hint(app, server):
    await send_message(app, "/nonexistent")
    assert "Не знаю такой команды" in (server.sent_messages[-1]["text"] or "")


async def test_webhook_transport_checks_secret(app, server):
    """Webhook: без правильного секрета запрос отклоняется."""
    settings = app.settings
    settings.webhook_secret = "s3cret"
    received: list = []

    async def handler(update):
        received.append(update)

    transport = WebhookTransport(app.client, handler, settings)
    test_server = TestServer(transport.build_app())
    async with TestClient(test_server) as client:
        bad = await client.post(
            settings.webhook_path, json=make_message_update("тест"), headers={"X-Max-Bot-Api-Secret": "нет"}
        )
        assert bad.status == 403

        good = await client.post(
            settings.webhook_path,
            json=make_message_update("тест"),
            headers={"X-Max-Bot-Api-Secret": "s3cret"},
        )
        assert good.status == 200
        await asyncio.sleep(0.2)
        assert received and received[0].text == "тест"
