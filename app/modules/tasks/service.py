"""Бизнес-логика задач: разбор сообщения, черновики, задачи, напоминания.

Модуль не знает про HTTP и MAX: он работает с репозиториями и возвращает
данные, а рендерингом занимается views.py.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.db import (
    DRAFT_APPROVED,
    DRAFT_PENDING,
    DRAFT_REJECTED,
    DRAFT_WAIT_ADMIN,
    STATUS_CANCELED,
    STATUS_DONE,
    STATUS_OPEN,
    Draft,
    Task,
    now_ts,
)
from app.domain import Candidate, clean_title, extract_candidate, parse_due
from app.domain.repeat import RepeatRule, next_occurrence

if TYPE_CHECKING:  # pragma: no cover
    from app.core.app import BotApp

log = logging.getLogger(__name__)


class TaskService:
    """Операции над задачами, не зависящие от интерфейса."""

    def __init__(self, app: "BotApp") -> None:
        self.app = app
        self.settings = app.settings

    # --- анализ сообщения ---

    async def analyze(self, text: str, chat_id: int) -> Candidate:
        """Эвристики + (если подключена) LLM."""
        tz = self.settings.timezone
        candidate = extract_candidate(text, tz, require_mention=self.settings.strict_mentions)

        if self.app.llm.name == "none":
            return candidate

        now_iso = datetime.now(ZoneInfo(tz)).isoformat(timespec="minutes")
        extraction = await self.app.llm.extract_task(text, now_iso, tz)
        if extraction is None:
            return candidate

        if not extraction.is_task:
            candidate.confidence = min(candidate.confidence, 0.3)
            candidate.reasons.append("LLM: это не задача")
            return candidate

        if extraction.confidence < self.settings.llm_min_confidence:
            candidate.reasons.append(f"LLM: низкая уверенность {extraction.confidence:.2f}")
            return candidate

        # LLM дала ответ — берём её формулировку, срок разбираем нашим парсером
        title = clean_title(extraction.title) or candidate.title
        due = candidate.due
        if extraction.due_text:
            parsed = parse_due(extraction.due_text, tz)
            if parsed.found:
                due = parsed
        candidate.title = title
        candidate.due = due
        candidate.assignee_raw = extraction.assignee or candidate.assignee_raw
        candidate.confidence = extraction.confidence
        candidate.source = "llm"
        candidate.reasons.append("LLM подтвердила задачу")
        return candidate

    # --- черновики ---

    async def create_draft(
        self,
        chat_id: int,
        author_id: int,
        candidate: Candidate,
        is_admin: bool,
        message_mid: str = "",
    ) -> Draft:
        """Сохраняет черновик и возвращает его.

        Админ создаёт черновик в статусе PENDING (можно подтвердить сразу),
        остальные — в WAIT_ADMIN: нужно одобрение администратора.
        """
        assignee_id = None
        if candidate.assignee_raw:
            user = await self.app.users.resolve_alias(chat_id, candidate.assignee_raw)
            assignee_id = user.user_id if user else None

        status = DRAFT_PENDING if is_admin else DRAFT_WAIT_ADMIN
        draft_id = await self.app.drafts.create(
            chat_id=chat_id,
            author_id=author_id,
            title=candidate.title or "Без названия",
            assignee_id=assignee_id,
            assignee_raw=candidate.assignee_raw,
            due_ts=candidate.due.ts,
            due_text=candidate.due.text,
            status=status,
            confidence=candidate.confidence,
            source=candidate.source,
            message_mid=message_mid or None,
            repeat_rule=candidate.repeat.encode() if candidate.repeat else None,
        )
        draft = await self.app.drafts.get(draft_id)
        assert draft is not None
        return draft

    async def find_duplicate(self, chat_id: int, message_mid: str) -> Draft | None:
        """Защита от повторной обработки одного сообщения."""
        if not message_mid:
            return None
        rows = await self.app.db.fetchall(
            "SELECT * FROM drafts WHERE chat_id = ? AND message_mid = ? LIMIT 1",
            (chat_id, message_mid),
        )
        if not rows:
            return None
        row = rows[0]
        return Draft(
            id=row["id"], chat_id=row["chat_id"], author_id=row["author_id"],
            assignee_id=row["assignee_id"], assignee_raw=row["assignee_raw"], title=row["title"],
            due_ts=row["due_ts"], due_text=row["due_text"], status=row["status"],
            confidence=row["confidence"], source=row["source"], message_mid=row["message_mid"],
            created_at=row["created_at"],
        )

    async def approve(self, draft_id: int) -> Task | None:
        """Превращает черновик в задачу."""
        draft = await self.app.drafts.get(draft_id)
        if draft is None or draft.status in {DRAFT_APPROVED, DRAFT_REJECTED}:
            return None
        task_id = await self.app.tasks.create(
            chat_id=draft.chat_id,
            author_id=draft.author_id,
            title=draft.title,
            assignee_id=draft.assignee_id,
            assignee_raw=draft.assignee_raw,
            due_ts=draft.due_ts,
            due_text=draft.due_text,
            draft_id=draft.id,
            repeat_rule=draft.repeat_rule,
        )
        await self.app.drafts.set_status(draft_id, DRAFT_APPROVED)
        return await self.app.tasks.get(task_id)

    async def reject(self, draft_id: int) -> None:
        await self.app.drafts.set_status(draft_id, DRAFT_REJECTED)

    # --- операции над задачами ---

    async def complete(self, task_id: int) -> tuple[Task | None, Task | None]:
        """Закрывает задачу.

        Возвращает (закрытая задача, следующая задача по повтору).
        Если задача повторяющаяся, сразу создаётся её следующая копия —
        цепочка не рвётся, даже если исполнитель закрыл с опозданием.
        """
        task = await self.app.tasks.get(task_id)
        if task is None:
            return None, None
        if task.status == STATUS_DONE:
            return task, None

        await self.app.tasks.set_status(task_id, STATUS_DONE)
        closed = await self.app.tasks.get(task_id)

        next_task: Task | None = None
        rule = RepeatRule.decode(task.repeat_rule)
        if rule is not None:
            next_due = next_occurrence(task.due_ts, rule, self.settings.timezone)
            next_id = await self.app.tasks.create(
                chat_id=task.chat_id,
                author_id=task.author_id,
                title=task.title,
                assignee_id=task.assignee_id,
                assignee_raw=task.assignee_raw,
                due_ts=next_due,
                due_text=rule.describe(),
                repeat_rule=task.repeat_rule,
                parent_id=task.parent_id or task.id,
            )
            next_task = await self.app.tasks.get(next_id)
        return closed, next_task

    async def set_repeat(self, task_id: int, rule_raw: str | None) -> Task | None:
        """Включает, меняет или снимает повтор у задачи."""
        task = await self.app.tasks.get(task_id)
        if task is None:
            return None
        await self.app.tasks.set_repeat(task_id, rule_raw)
        return await self.app.tasks.get(task_id)

    async def cancel(self, task_id: int) -> Task | None:
        task = await self.app.tasks.get(task_id)
        if task is None:
            return None
        await self.app.tasks.set_status(task_id, STATUS_CANCELED)
        return await self.app.tasks.get(task_id)

    async def postpone(self, task_id: int, days: int = 1) -> Task | None:
        """Сдвигает срок на N дней (от текущего срока или от сегодня)."""
        task = await self.app.tasks.get(task_id)
        if task is None:
            return None
        tz = ZoneInfo(self.settings.timezone)
        base_ts = task.due_ts or int(datetime.now(tz).timestamp())
        new_ts = base_ts + days * 86400
        new_text = f"перенесено на {days} дн."
        await self.app.tasks.update_due(task_id, new_ts, new_text)
        return await self.app.tasks.get(task_id)

    async def set_due_from_text(self, task_id: int, text: str) -> tuple[Task | None, bool]:
        """Меняет срок по тексту («завтра в 10:00»). Возвращает (задача, распознан ли срок)."""
        due = parse_due(text, self.settings.timezone)
        if not due.found:
            return None, False
        task = await self.app.tasks.get(task_id)
        if task is None:
            return None, False
        await self.app.tasks.update_due(task_id, due.ts, due.text)
        return await self.app.tasks.get(task_id), True

    async def list_open(self, chat_id: int, assignee_id: int | None = None) -> list[Task]:
        return await self.app.tasks.list_tasks(chat_id, STATUS_OPEN, assignee_id=assignee_id)

    async def stats(self, chat_id: int) -> dict[str, Any]:
        counts = await self.app.tasks.stats(chat_id)
        overdue = await self.app.tasks.overdue(now_ts())
        return {
            **counts,
            "overdue": len([t for t in overdue if t.chat_id == chat_id]),
        }

    # --- фоновые проверки ---

    async def collect_reminders(self, window_minutes: int) -> list[tuple[Task, str]]:
        """Возвращает задачи, по которым нужно напомнить, и тип напоминания."""
        now = now_ts()
        result: list[tuple[Task, str]] = []

        for task in await self.app.tasks.due_soon(now, now + window_minutes * 60):
            if not await self.app.reminders.was_sent(task.id, "soon"):
                result.append((task, "soon"))

        for task in await self.app.tasks.overdue(now):
            if not await self.app.reminders.was_sent(task.id, "overdue"):
                result.append((task, "overdue"))
        return result

    async def mark_reminded(self, task_id: int, kind: str) -> None:
        await self.app.reminders.mark_sent(task_id, kind)

    async def waiting_drafts(self, older_than_minutes: int) -> list[Draft]:
        """Черновики, которые давно ждут одобрения администратора."""
        threshold = int(time.time()) - older_than_minutes * 60
        rows = await self.app.db.fetchall(
            "SELECT * FROM drafts WHERE status = ? AND created_at <= ?",
            (DRAFT_WAIT_ADMIN, threshold),
        )
        return [
            Draft(
                id=r["id"], chat_id=r["chat_id"], author_id=r["author_id"],
                assignee_id=r["assignee_id"], assignee_raw=r["assignee_raw"], title=r["title"],
                due_ts=r["due_ts"], due_text=r["due_text"], status=r["status"],
                confidence=r["confidence"], source=r["source"], message_mid=r["message_mid"],
                created_at=r["created_at"],
            )
            for r in rows
        ]
