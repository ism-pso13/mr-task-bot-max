"""Тесты новых возможностей: повторы, личные напоминания, веб-админка."""

from __future__ import annotations

import base64
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app.admin.web import AdminWeb
from app.domain import extract_candidate, parse_repeat
from app.domain.repeat import RepeatRule, next_occurrence

MSK = ZoneInfo("Europe/Moscow")


# ---------- повторы: домен ----------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("каждый день", "daily"),
        ("ежедневно", "daily"),
        ("каждую пятницу", "weekly:4"),
        ("по понедельникам", "weekly:0"),
        ("каждую неделю", "interval:1:week"),
        ("каждый месяц", "monthly"),
        ("каждые 3 дня", "interval:3:day"),
        ("каждые 2 недели", "interval:2:week"),
    ],
)
def test_parse_repeat(text: str, expected: str) -> None:
    rule = parse_repeat(text)
    assert rule is not None, text
    assert rule.encode() == expected


def test_parse_repeat_absent() -> None:
    assert parse_repeat("обычная задача без повтора") is None


def test_repeat_roundtrip() -> None:
    for encoded in ("daily", "weekly:4", "monthly", "interval:3:day"):
        rule = RepeatRule.decode(encoded)
        assert rule is not None
        assert rule.encode() == encoded


def test_next_occurrence_weekly_picks_nearest() -> None:
    """От четверга «каждую пятницу» — ближайшая пятница, а не через неделю."""
    thursday = int(datetime(2026, 11, 26, 10, 0, tzinfo=MSK).timestamp())
    rule = RepeatRule.decode("weekly:4")
    assert rule is not None
    nxt = datetime.fromtimestamp(next_occurrence(thursday, rule, "Europe/Moscow"), MSK)
    assert nxt.strftime("%Y-%m-%d %H:%M") == "2026-11-27 10:00"


def test_next_occurrence_daily_and_monthly() -> None:
    base = int(datetime(2026, 11, 26, 10, 0, tzinfo=MSK).timestamp())
    daily = RepeatRule.decode("daily")
    monthly = RepeatRule.decode("monthly")
    assert daily and monthly
    assert datetime.fromtimestamp(next_occurrence(base, daily, "Europe/Moscow"), MSK).day == 27
    assert datetime.fromtimestamp(next_occurrence(base, monthly, "Europe/Moscow"), MSK).month == 12


def test_monthly_clamps_31st() -> None:
    """31 января + месяц = 28/29 февраля, а не ошибка."""
    base = int(datetime(2027, 1, 31, 9, 0, tzinfo=MSK).timestamp())
    rule = RepeatRule.decode("monthly")
    assert rule is not None
    nxt = datetime.fromtimestamp(next_occurrence(base, rule, "Europe/Moscow"), MSK)
    assert nxt.month == 2
    assert nxt.day in (28, 29)


def test_candidate_has_repeat_and_clean_title() -> None:
    candidate = extract_candidate("@Иван каждый день в 9:00 присылать сводку", "Europe/Moscow")
    assert candidate.is_task
    assert candidate.repeat is not None and candidate.repeat.encode() == "daily"
    assert "каждый день" not in candidate.title.lower()
    assert "присылать" in candidate.title.lower()


# ---------- повторы: сквозной сценарий ----------


async def test_complete_creates_next_occurrence(app, server):
    task_id = await app.tasks.create(
        chat_id=100,
        author_id=1,
        title="Ежедневная сводка",
        assignee_id=1,
        due_ts=1_764_000_000,
        repeat_rule="daily",
    )
    closed, next_task = await app.tasks_service().complete(task_id)

    assert closed is not None and closed.status == "DONE"
    assert next_task is not None
    assert next_task.status == "OPEN"
    assert next_task.parent_id == task_id
    assert next_task.repeat_rule == "daily"
    assert next_task.due_ts is not None and closed.due_ts is not None
    assert next_task.due_ts > closed.due_ts


async def test_complete_without_repeat_creates_nothing(app, server):
    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Разово")
    closed, next_task = await app.tasks_service().complete(task_id)
    assert closed is not None
    assert next_task is None
    assert len(await app.tasks.list_tasks(100, status=None)) == 1


async def test_repeat_from_message_to_task(app, server):
    """Сообщение с «каждый день» → черновик с повтором → задача с повтором."""
    from mock_max_server import make_message_update
    from app.platforms.max.types import parse_update

    await app.handle_update(
        parse_update(make_message_update("@Иван каждый день в 9:00 присылать сводку", mid="m-1"))
    )
    draft = (await app.drafts.list_by_status(100, "PENDING"))[0]
    assert draft.repeat_rule == "daily"

    from mock_max_server import make_callback_update

    await app.handle_update(parse_update(make_callback_update(f"tasks:approve:{draft.id}")))
    task = (await app.tasks.list_tasks(100))[0]
    assert task.repeat_rule == "daily"


# ---------- личные напоминания ----------


async def test_dm_sent_when_available(app, server):
    await app.users.remember(chat_id=100, user_id=1, first_name="Иван")
    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Отчёт", assignee_id=1)
    task = await app.tasks.get(task_id)
    assert task is not None

    where = await app.notify.notify_assignee(task, "⏰ Скоро срок")
    assert where == "dm"
    assert server.sent_messages[-1]["user_id"] == "1"
    assert server.sent_messages[-1]["chat_id"] is None


async def test_dm_falls_back_to_chat(app, server):
    await app.users.remember(chat_id=100, user_id=1, first_name="Иван")
    server.fail_user_ids = {1}
    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Отчёт", assignee_id=1)
    task = await app.tasks.get(task_id)
    assert task is not None

    where = await app.notify.notify_assignee(task, "⏰ Скоро срок")
    assert where == "chat"
    assert server.sent_messages[-1]["chat_id"] == "100"
    assert await app.users.get_dm_ok(100, 1) is False

    # Вторая попытка уже не тратит запрос на ЛС
    before = len(server.sent_messages)
    where = await app.notify.notify_assignee(task, "⏰ Ещё раз")
    assert where == "chat"
    assert len(server.sent_messages) - before == 1


async def test_dm_disabled_by_chat_settings(app, server):
    await app.users.remember(chat_id=100, user_id=1, first_name="Иван")
    await app.chat_settings.set(100, dm_reminders=False)
    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Отчёт", assignee_id=1)
    task = await app.tasks.get(task_id)
    assert task is not None

    where = await app.notify.notify_assignee(task, "⏰ Скоро срок")
    assert where == "chat"


async def test_dm_global_switch(app, server):
    app.settings.dm_reminders = False
    await app.users.remember(chat_id=100, user_id=1, first_name="Иван")
    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Отчёт", assignee_id=1)
    task = await app.tasks.get(task_id)
    assert task is not None
    assert await app.notify.notify_assignee(task, "⏰ Скоро срок") == "chat"


# ---------- веб-админка ----------


def _auth(user: str = "admin", password: str = "secret") -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


async def test_admin_requires_auth(app):
    app.settings.admin_web_user = "admin"
    app.settings.admin_web_password = "secret"
    admin = AdminWeb(app)

    async with TestClient(TestServer(admin.build_app())) as client:
        assert (await client.get("/")).status == 401
        assert (await client.get("/", headers=_auth(password="nope"))).status == 401
        assert (await client.get("/", headers=_auth())).status == 200


async def test_admin_pages_and_actions(app):
    app.settings.admin_web_user = "admin"
    app.settings.admin_web_password = "secret"
    task_id = await app.tasks.create(chat_id=100, author_id=1, title="Проверить смету", assignee_id=1)
    await app.tasks.set_repeat(task_id, "daily")
    draft_id = await app.drafts.create(chat_id=100, author_id=2, title="Согласовать договор")

    admin = AdminWeb(app)
    async with TestClient(TestServer(admin.build_app())) as client:
        tasks_page = await client.get("/tasks", headers=_auth())
        assert "Проверить смету" in await tasks_page.text()

        drafts_page = await client.get("/drafts", headers=_auth())
        assert "Согласовать договор" in await drafts_page.text()

        health = await (await client.get("/api/health", headers=_auth())).json()
        assert health["transport"] == "polling"

        approve = await client.post(
            f"/actions/draft/{draft_id}/approve", headers=_auth(), allow_redirects=False
        )
        assert approve.status == 302
        assert len(await app.tasks.list_tasks(100, status=None)) == 2

        close = await client.post(
            f"/actions/task/{task_id}/close", headers=_auth(), allow_redirects=False
        )
        assert close.status == 302
        tasks = await app.tasks.list_tasks(100, status=None)
        assert len(tasks) == 3  # закрытая, созданная из черновика, следующая по повтору


async def test_admin_without_password_does_not_start(app):
    app.settings.admin_web_enabled = True
    app.settings.admin_web_password = ""
    admin = AdminWeb(app)
    await admin.start()
    assert admin._runner is None
