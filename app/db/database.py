"""Слой БД: подключение к SQLite и применение миграций.

SQLite выбран как в исходном проекте: одна база, без внешнего сервера.
Все временные метки хранятся как Unix epoch в секундах (UTC) — это устраняет
проблему сравнения ISO-строк с разными смещениями часовых поясов.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable, Sequence

import aiosqlite

log = logging.getLogger(__name__)

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_users (
            chat_id    INTEGER NOT NULL,
            user_id    INTEGER NOT NULL,
            username   TEXT,
            first_name TEXT,
            last_name  TEXT,
            is_bot     INTEGER NOT NULL DEFAULT 0,
            seen_at    INTEGER NOT NULL,
            PRIMARY KEY (chat_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS user_regex (
            chat_id    INTEGER NOT NULL,
            user_id    INTEGER NOT NULL,
            pattern    TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (chat_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS drafts (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id      INTEGER NOT NULL,
            author_id    INTEGER NOT NULL,
            assignee_id  INTEGER,
            assignee_raw TEXT,
            title        TEXT NOT NULL,
            due_ts       INTEGER,
            due_text     TEXT,
            status       TEXT NOT NULL,
            confidence   REAL NOT NULL DEFAULT 0,
            source       TEXT NOT NULL DEFAULT 'heuristic',
            message_mid  TEXT,
            created_at   INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_drafts_chat_status ON drafts(chat_id, status);

        CREATE TABLE IF NOT EXISTS tasks (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id      INTEGER NOT NULL,
            author_id    INTEGER NOT NULL,
            assignee_id  INTEGER,
            assignee_raw TEXT,
            title        TEXT NOT NULL,
            due_ts       INTEGER,
            due_text     TEXT,
            status       TEXT NOT NULL DEFAULT 'OPEN',
            draft_id     INTEGER,
            created_at   INTEGER NOT NULL,
            done_at      INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_chat_status ON tasks(chat_id, status);
        CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(status, due_ts);

        CREATE TABLE IF NOT EXISTS reminder_log (
            task_id INTEGER NOT NULL,
            kind    TEXT NOT NULL,
            sent_at INTEGER NOT NULL,
            PRIMARY KEY (task_id, kind)
        );

        CREATE TABLE IF NOT EXISTS bot_state (
            key        TEXT PRIMARY KEY,
            value      TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        );
        """,
    ),
    (
        2,
        """
        -- Повторяющиеся задачи: правило хранится на задаче, цепочка — через parent_id
        ALTER TABLE tasks ADD COLUMN repeat_rule TEXT;
        ALTER TABLE tasks ADD COLUMN parent_id INTEGER;
        CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_id);

        -- Можно ли писать исполнителю в личку (MAX требует, чтобы он начал диалог)
        ALTER TABLE chat_users ADD COLUMN dm_ok INTEGER NOT NULL DEFAULT 1;

        -- Настройки на чат: что присылать
        CREATE TABLE IF NOT EXISTS chat_settings (
            chat_id        INTEGER PRIMARY KEY,
            digest_enabled INTEGER NOT NULL DEFAULT 1,
            dm_reminders   INTEGER NOT NULL DEFAULT 1,
            updated_at     INTEGER NOT NULL
        );
        """,
    ),
    (
        3,
        """
        -- Повтор нужно помнить уже на этапе черновика, иначе он теряется
        -- между «предложил» и «создал».
        ALTER TABLE drafts ADD COLUMN repeat_rule TEXT;
        """,
    ),
]


class Database:
    """Тонкая обёртка над aiosqlite с миграциями."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База не открыта: вызовите connect()")
        return self._conn

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self.migrate()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def migrate(self) -> None:
        # Таблица meta создаётся до чтения версии: на новой базе её ещё нет.
        await self.conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        await self.conn.commit()

        current = int(await self.get_meta("schema_version", "0") or 0)
        for version, sql in MIGRATIONS:
            if version <= current:
                continue
            log.info("Применяю миграцию схемы #%s", version)
            await self.conn.executescript(sql)
            await self.set_meta("schema_version", str(version))
            await self.conn.commit()

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        await self.conn.execute(sql, params)
        await self.conn.commit()

    async def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        await self.conn.executemany(sql, list(rows))
        await self.conn.commit()

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Row | None:
        async with self.conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[aiosqlite.Row]:
        async with self.conn.execute(sql, params) as cursor:
            return list(await cursor.fetchall())

    async def insert(self, sql: str, params: Sequence[Any] = ()) -> int:
        async with self.conn.execute(sql, params) as cursor:
            await self.conn.commit()
            return int(cursor.lastrowid or 0)

    # --- meta ---

    async def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = await self.fetchone("SELECT value FROM meta WHERE key = ?", (key,))
        return row["value"] if row else default

    async def set_meta(self, key: str, value: str) -> None:
        await self.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
