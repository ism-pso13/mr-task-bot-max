"""Репозитории: единственное место, где живут SQL-запросы.

Модули работают через репозитории, а не через SQL напрямую — так проще
тестировать и менять схему.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from app.db.database import Database

STATUS_OPEN = "OPEN"
STATUS_DONE = "DONE"
STATUS_CANCELED = "CANCELED"

DRAFT_PENDING = "PENDING"        # черновик от админа, ждёт кнопок
DRAFT_WAIT_ADMIN = "WAIT_ADMIN"  # черновик от не-админа, ждёт одобрения
DRAFT_APPROVED = "APPROVED"
DRAFT_REJECTED = "REJECTED"
DRAFT_CANCELED = "CANCELED"


def now_ts() -> int:
    return int(time.time())


@dataclass(slots=True)
class User:
    chat_id: int
    user_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    is_bot: bool = False

    @property
    def display_name(self) -> str:
        parts = [p for p in (self.first_name, self.last_name) if p]
        if parts:
            return " ".join(parts)
        return self.username or str(self.user_id)


@dataclass(slots=True)
class Draft:
    id: int
    chat_id: int
    author_id: int
    assignee_id: int | None
    assignee_raw: str | None
    title: str
    due_ts: int | None
    due_text: str | None
    status: str
    confidence: float
    source: str
    message_mid: str | None
    created_at: int
    repeat_rule: str | None = None


@dataclass(slots=True)
class Task:
    id: int
    chat_id: int
    author_id: int
    assignee_id: int | None
    assignee_raw: str | None
    title: str
    due_ts: int | None
    due_text: str | None
    status: str
    draft_id: int | None
    created_at: int
    done_at: int | None
    repeat_rule: str | None = None
    parent_id: int | None = None

    @property
    def is_recurring(self) -> bool:
        return bool(self.repeat_rule)


def _row_to_draft(row: Any) -> Draft:
    keys = row.keys()
    return Draft(
        id=row["id"],
        chat_id=row["chat_id"],
        author_id=row["author_id"],
        assignee_id=row["assignee_id"],
        assignee_raw=row["assignee_raw"],
        title=row["title"],
        due_ts=row["due_ts"],
        due_text=row["due_text"],
        status=row["status"],
        confidence=row["confidence"],
        source=row["source"],
        message_mid=row["message_mid"],
        created_at=row["created_at"],
        repeat_rule=row["repeat_rule"] if "repeat_rule" in keys else None,
    )


def _row_to_task(row: Any) -> Task:
    keys = row.keys()
    return Task(
        id=row["id"],
        chat_id=row["chat_id"],
        author_id=row["author_id"],
        assignee_id=row["assignee_id"],
        assignee_raw=row["assignee_raw"],
        title=row["title"],
        due_ts=row["due_ts"],
        due_text=row["due_text"],
        status=row["status"],
        draft_id=row["draft_id"],
        created_at=row["created_at"],
        done_at=row["done_at"],
        repeat_rule=row["repeat_rule"] if "repeat_rule" in keys else None,
        parent_id=row["parent_id"] if "parent_id" in keys else None,
    )


class UserRepo:
    """Пользователи, которых видел бот, и regex-профили для сопоставления имён."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def remember(
        self,
        chat_id: int,
        user_id: int,
        username: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        is_bot: bool = False,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO chat_users(chat_id, user_id, username, first_name, last_name, is_bot, seen_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                username   = COALESCE(excluded.username, chat_users.username),
                first_name = COALESCE(excluded.first_name, chat_users.first_name),
                last_name  = COALESCE(excluded.last_name, chat_users.last_name),
                is_bot     = excluded.is_bot,
                seen_at    = excluded.seen_at
            """,
            (chat_id, user_id, username, first_name, last_name, int(is_bot), now_ts()),
        )

    async def list_users(self, chat_id: int) -> list[User]:
        rows = await self.db.fetchall(
            "SELECT * FROM chat_users WHERE chat_id = ? AND is_bot = 0 ORDER BY first_name COLLATE NOCASE",
            (chat_id,),
        )
        return [
            User(
                chat_id=r["chat_id"],
                user_id=r["user_id"],
                username=r["username"],
                first_name=r["first_name"],
                last_name=r["last_name"],
                is_bot=bool(r["is_bot"]),
            )
            for r in rows
        ]

    async def get_user(self, chat_id: int, user_id: int) -> User | None:
        row = await self.db.fetchone(
            "SELECT * FROM chat_users WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )
        if row is None:
            return None
        return User(
            chat_id=row["chat_id"],
            user_id=row["user_id"],
            username=row["username"],
            first_name=row["first_name"],
            last_name=row["last_name"],
            is_bot=bool(row["is_bot"]),
        )

    async def set_dm_ok(self, chat_id: int, user_id: int, ok: bool) -> None:
        """Запоминает, можно ли писать этому человеку в личку.

        MAX разрешает боту писать в личный диалог только тому, кто сам его начал,
        поэтому неудачная попытка запоминается, чтобы не тратить запросы.
        """
        await self.db.execute(
            "UPDATE chat_users SET dm_ok = ? WHERE chat_id = ? AND user_id = ?",
            (int(ok), chat_id, user_id),
        )

    async def get_dm_ok(self, chat_id: int, user_id: int) -> bool:
        row = await self.db.fetchone(
            "SELECT dm_ok FROM chat_users WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )
        if row is None:
            return True
        return bool(row["dm_ok"])

    async def set_regex(self, chat_id: int, user_id: int, pattern: str) -> None:
        # Проверяем регулярку до сохранения: битый профиль не должен ломать поиск.
        re.compile(pattern)
        await self.db.execute(
            """
            INSERT INTO user_regex(chat_id, user_id, pattern, updated_at) VALUES(?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                pattern = excluded.pattern, updated_at = excluded.updated_at
            """,
            (chat_id, user_id, pattern, now_ts()),
        )

    async def clear_regex(self, chat_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM user_regex WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )

    async def get_regex(self, chat_id: int, user_id: int) -> str | None:
        row = await self.db.fetchone(
            "SELECT pattern FROM user_regex WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )
        return row["pattern"] if row else None

    async def resolve_alias(self, chat_id: int, alias: str) -> User | None:
        """Сопоставляет "@Иван"/"иван" реальному пользователю чата.

        Порядок: точный username → regex-профиль → совпадение по имени.
        """
        alias_clean = alias.strip().lstrip("@").lower()
        if not alias_clean:
            return None

        users = await self.list_users(chat_id)
        for user in users:
            if user.username and user.username.lower() == alias_clean:
                return user

        for user in users:
            pattern = await self.get_regex(chat_id, user.user_id)
            if not pattern:
                continue
            try:
                if re.search(pattern, alias, re.IGNORECASE):
                    return user
            except re.error:
                continue

        for user in users:
            haystack = " ".join(
                filter(None, [user.first_name, user.last_name, user.username])
            ).lower()
            if alias_clean and alias_clean in haystack:
                return user
        return None


class DraftRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        chat_id: int,
        author_id: int,
        title: str,
        assignee_id: int | None = None,
        assignee_raw: str | None = None,
        due_ts: int | None = None,
        due_text: str | None = None,
        status: str = DRAFT_PENDING,
        confidence: float = 0.0,
        source: str = "heuristic",
        message_mid: str | None = None,
        repeat_rule: str | None = None,
    ) -> int:
        return await self.db.insert(
            """
            INSERT INTO drafts(chat_id, author_id, assignee_id, assignee_raw, title,
                               due_ts, due_text, status, confidence, source, message_mid,
                               created_at, repeat_rule)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chat_id, author_id, assignee_id, assignee_raw, title,
                due_ts, due_text, status, confidence, source, message_mid,
                now_ts(), repeat_rule,
            ),
        )

    async def get(self, draft_id: int) -> Draft | None:
        row = await self.db.fetchone("SELECT * FROM drafts WHERE id = ?", (draft_id,))
        return _row_to_draft(row) if row else None

    async def update(self, draft_id: int, **fields: Any) -> None:
        allowed = {"title", "assignee_id", "assignee_raw", "due_ts", "due_text", "status", "confidence", "repeat_rule"}
        sets, params = [], []
        for key, value in fields.items():
            if key not in allowed:
                continue
            sets.append(f"{key} = ?")
            params.append(value)
        if not sets:
            return
        params.append(draft_id)
        await self.db.execute(f"UPDATE drafts SET {', '.join(sets)} WHERE id = ?", params)

    async def set_status(self, draft_id: int, status: str) -> None:
        await self.update(draft_id, status=status)

    async def list_by_status(self, chat_id: int, status: str, limit: int = 50) -> list[Draft]:
        rows = await self.db.fetchall(
            "SELECT * FROM drafts WHERE chat_id = ? AND status = ? ORDER BY id DESC LIMIT ?",
            (chat_id, status, limit),
        )
        return [_row_to_draft(r) for r in rows]

    async def delete(self, draft_id: int) -> None:
        await self.db.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))


class TaskRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(
        self,
        chat_id: int,
        author_id: int,
        title: str,
        assignee_id: int | None = None,
        assignee_raw: str | None = None,
        due_ts: int | None = None,
        due_text: str | None = None,
        draft_id: int | None = None,
        repeat_rule: str | None = None,
        parent_id: int | None = None,
    ) -> int:
        return await self.db.insert(
            """
            INSERT INTO tasks(chat_id, author_id, assignee_id, assignee_raw, title,
                              due_ts, due_text, status, draft_id, created_at, repeat_rule, parent_id)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chat_id, author_id, assignee_id, assignee_raw, title,
                due_ts, due_text, STATUS_OPEN, draft_id, now_ts(), repeat_rule, parent_id,
            ),
        )

    async def get(self, task_id: int) -> Task | None:
        row = await self.db.fetchone("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return _row_to_task(row) if row else None

    async def set_status(self, task_id: int, status: str) -> None:
        done_at = now_ts() if status == STATUS_DONE else None
        await self.db.execute(
            "UPDATE tasks SET status = ?, done_at = ? WHERE id = ?", (status, done_at, task_id)
        )

    async def update_due(self, task_id: int, due_ts: int | None, due_text: str | None) -> None:
        await self.db.execute(
            "UPDATE tasks SET due_ts = ?, due_text = ? WHERE id = ?", (due_ts, due_text, task_id)
        )

    async def set_repeat(self, task_id: int, rule_raw: str | None) -> None:
        """Включает или снимает повтор у задачи."""
        await self.db.execute(
            "UPDATE tasks SET repeat_rule = ? WHERE id = ?", (rule_raw, task_id)
        )

    async def list_recurring(self, chat_id: int) -> list[Task]:
        """Открытые задачи с повтором (для админки и отчётов)."""
        rows = await self.db.fetchall(
            "SELECT * FROM tasks WHERE chat_id = ? AND status = ? AND repeat_rule IS NOT NULL",
            (chat_id, STATUS_OPEN),
        )
        return [_row_to_task(r) for r in rows]

    async def list_tasks(
        self,
        chat_id: int,
        status: str | None = STATUS_OPEN,
        assignee_id: int | None = None,
        due_from: int | None = None,
        due_to: int | None = None,
        limit: int = 100,
    ) -> list[Task]:
        sql = "SELECT * FROM tasks WHERE chat_id = ?"
        params: list[Any] = [chat_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        if assignee_id is not None:
            sql += " AND assignee_id = ?"
            params.append(assignee_id)
        if due_from is not None:
            sql += " AND due_ts IS NOT NULL AND due_ts >= ?"
            params.append(due_from)
        if due_to is not None:
            sql += " AND due_ts IS NOT NULL AND due_ts <= ?"
            params.append(due_to)
        sql += " ORDER BY COALESCE(due_ts, 9999999999), id LIMIT ?"
        params.append(limit)
        rows = await self.db.fetchall(sql, params)
        return [_row_to_task(r) for r in rows]

    async def due_soon(self, now: int, until: int) -> list[Task]:
        rows = await self.db.fetchall(
            "SELECT * FROM tasks WHERE status = ? AND due_ts IS NOT NULL AND due_ts BETWEEN ? AND ?",
            (STATUS_OPEN, now, until),
        )
        return [_row_to_task(r) for r in rows]

    async def overdue(self, now: int) -> list[Task]:
        rows = await self.db.fetchall(
            "SELECT * FROM tasks WHERE status = ? AND due_ts IS NOT NULL AND due_ts < ?",
            (STATUS_OPEN, now),
        )
        return [_row_to_task(r) for r in rows]

    async def list_chats_with_open(self) -> list[int]:
        """Чаты, где есть открытые задачи (для ежедневной сводки)."""
        rows = await self.db.fetchall(
            "SELECT DISTINCT chat_id FROM tasks WHERE status = ?", (STATUS_OPEN,)
        )
        return [int(row["chat_id"]) for row in rows]

    async def stats(self, chat_id: int) -> dict[str, int]:
        rows = await self.db.fetchall(
            "SELECT status, COUNT(*) AS cnt FROM tasks WHERE chat_id = ? GROUP BY status", (chat_id,)
        )
        result = {STATUS_OPEN: 0, STATUS_DONE: 0, STATUS_CANCELED: 0}
        for row in rows:
            result[row["status"]] = row["cnt"]
        return result

    async def purge(self, chat_id: int) -> int:
        row = await self.db.fetchone(
            "SELECT COUNT(*) AS cnt FROM tasks WHERE chat_id = ?", (chat_id,)
        )
        count = int(row["cnt"]) if row else 0
        await self.db.execute("DELETE FROM tasks WHERE chat_id = ?", (chat_id,))
        await self.db.execute("DELETE FROM reminder_log")
        return count


class ReminderRepo:
    """Журнал отправленных напоминаний, чтобы не спамить повторно."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def was_sent(self, task_id: int, kind: str) -> bool:
        row = await self.db.fetchone(
            "SELECT 1 FROM reminder_log WHERE task_id = ? AND kind = ?", (task_id, kind)
        )
        return row is not None

    async def mark_sent(self, task_id: int, kind: str) -> None:
        await self.db.execute(
            "INSERT OR IGNORE INTO reminder_log(task_id, kind, sent_at) VALUES(?, ?, ?)",
            (task_id, kind, now_ts()),
        )


class ChatSettingsRepo:
    """Настройки на конкретный чат: присылать ли сводку и личные напоминания."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, chat_id: int) -> dict[str, bool]:
        row = await self.db.fetchone(
            "SELECT digest_enabled, dm_reminders FROM chat_settings WHERE chat_id = ?", (chat_id,)
        )
        if row is None:
            return {"digest_enabled": True, "dm_reminders": True}
        return {
            "digest_enabled": bool(row["digest_enabled"]),
            "dm_reminders": bool(row["dm_reminders"]),
        }

    async def set(self, chat_id: int, **flags: bool) -> None:
        current = await self.get(chat_id)
        merged = {**current, **{k: bool(v) for k, v in flags.items() if k in current}}
        await self.db.execute(
            """
            INSERT INTO chat_settings(chat_id, digest_enabled, dm_reminders, updated_at)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                digest_enabled = excluded.digest_enabled,
                dm_reminders   = excluded.dm_reminders,
                updated_at     = excluded.updated_at
            """,
            (chat_id, int(merged["digest_enabled"]), int(merged["dm_reminders"]), now_ts()),
        )


class StateRepo:
    """FSM-состояния на диске: переживают перезапуск бота."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def key(chat_id: int, user_id: int) -> str:
        return f"state:{chat_id}:{user_id}"

    async def get(self, chat_id: int, user_id: int) -> tuple[str, dict] | None:
        import json

        row = await self.db.fetchone(
            "SELECT value FROM bot_state WHERE key = ?", (self.key(chat_id, user_id),)
        )
        if row is None:
            return None
        try:
            payload = json.loads(row["value"])
        except ValueError:
            return None
        return payload.get("name", ""), payload.get("data", {})

    async def set(self, chat_id: int, user_id: int, name: str, data: dict | None = None) -> None:
        import json

        await self.db.execute(
            "INSERT INTO bot_state(key, value, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (self.key(chat_id, user_id), json.dumps({"name": name, "data": data or {}}, ensure_ascii=False), now_ts()),
        )

    async def clear(self, chat_id: int, user_id: int) -> None:
        await self.db.execute("DELETE FROM bot_state WHERE key = ?", (self.key(chat_id, user_id),))

    async def clear_prefix(self, prefix: str) -> None:
        await self.db.execute("DELETE FROM bot_state WHERE key LIKE ?", (f"{prefix}%",))
