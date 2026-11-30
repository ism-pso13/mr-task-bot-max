"""Тесты слоя БД: миграции, задачи, состояния, regex-профили."""

from __future__ import annotations

from app.db import Database, DraftRepo, StateRepo, TaskRepo, UserRepo, now_ts


async def test_migrations_and_meta(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    await db.connect()
    try:
        version = await db.get_meta("schema_version")
        assert version is not None and int(version) >= 3
        tables = await db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")
        names = {row["name"] for row in tables}
        assert {"tasks", "drafts", "chat_users", "bot_state", "reminder_log", "chat_settings"} <= names

        # Колонки, добавленные миграциями 2 и 3
        task_columns = {row["name"] for row in await db.fetchall("PRAGMA table_info(tasks)")}
        draft_columns = {row["name"] for row in await db.fetchall("PRAGMA table_info(drafts)")}
        assert {"repeat_rule", "parent_id"} <= task_columns
        assert "repeat_rule" in draft_columns
    finally:
        await db.close()


async def test_task_lifecycle(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    await db.connect()
    try:
        repo = TaskRepo(db)
        task_id = await repo.create(
            chat_id=1, author_id=10, title="Проверить смету", assignee_id=20, due_ts=now_ts() + 3600
        )
        task = await repo.get(task_id)
        assert task is not None and task.status == "OPEN"

        await repo.set_status(task_id, "DONE")
        task = await repo.get(task_id)
        assert task is not None and task.done_at is not None

        counts = await repo.stats(1)
        assert counts["DONE"] == 1 and counts["OPEN"] == 0
        assert await repo.list_chats_with_open() == []
    finally:
        await db.close()


async def test_due_windows(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    await db.connect()
    try:
        repo = TaskRepo(db)
        now = now_ts()
        soon = await repo.create(chat_id=1, author_id=1, title="Скоро", due_ts=now + 120)
        late = await repo.create(chat_id=1, author_id=1, title="Просрочено", due_ts=now - 120)
        await repo.create(chat_id=1, author_id=1, title="Без срока")

        assert [t.id for t in await repo.due_soon(now, now + 600)] == [soon]
        assert [t.id for t in await repo.overdue(now)] == [late]
    finally:
        await db.close()


async def test_user_regex_resolution(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    await db.connect()
    try:
        users = UserRepo(db)
        await users.remember(chat_id=1, user_id=5, username="ivan_p", first_name="Иван", last_name="Петров")
        await users.remember(chat_id=1, user_id=6, username=None, first_name="Анна", last_name="Сидорова")

        assert (await users.resolve_alias(1, "@ivan_p")).user_id == 5
        assert (await users.resolve_alias(1, "Иван")).user_id == 5
        assert (await users.resolve_alias(1, "Анна")).user_id == 6

        await users.set_regex(1, 6, r"Анют\w*")
        assert (await users.resolve_alias(1, "Анюта")).user_id == 6

        await users.clear_regex(1, 6)
        assert await users.get_regex(1, 6) is None
    finally:
        await db.close()


async def test_state_survives(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    await db.connect()
    try:
        states = StateRepo(db)
        await states.set(1, 2, "tasks:due", {"task_id": 7})
        name, data = await states.get(1, 2)
        assert name == "tasks:due" and data["task_id"] == 7
        await states.clear(1, 2)
        assert await states.get(1, 2) is None
    finally:
        await db.close()
