"""Тексты и клавиатуры модуля задач."""

from __future__ import annotations

from app.core.keyboards import Keyboard, callback_button, payload
from app.db import Draft, Task
from app.domain.repeat import RepeatRule
from app.domain.text import shorten
from app.platforms.max.render import bold, escape_md, format_dt, plural


def repeat_note(raw: str | None) -> str:
    """Строка «повтор: …» для карточки или пустая строка."""
    rule = RepeatRule.decode(raw)
    return f"🔁 Повтор: {rule.describe()}" if rule else ""


def draft_keyboard(draft: Draft, is_admin: bool) -> Keyboard:
    kb = Keyboard()
    approve_text = "✅ Создать" if is_admin else "✅ Подтвердить"
    kb.row(
        callback_button(approve_text, payload("tasks", "approve", draft.id)),
        callback_button("📅 Срок", payload("tasks", "due", draft.id)),
    )
    kb.row(callback_button("❌ Отклонить", payload("tasks", "reject", draft.id)))
    return kb


def draft_text(draft: Draft, author_name: str, is_admin: bool) -> str:
    lines = [bold("Похоже на задачу") if is_admin else bold("Черновик задачи — нужно подтверждение")]
    lines.append("")
    lines.append(f"📌 {escape_md(draft.title)}")
    if draft.assignee_id or draft.assignee_raw:
        lines.append(f"👤 Исполнитель: {escape_md(draft.assignee_raw or str(draft.assignee_id))}")
    lines.append(f"⏰ Срок: {format_dt(draft.due_ts, with_time=True)}")
    repeat = repeat_note(draft.repeat_rule)
    if repeat:
        lines.append(repeat)
    if draft.source == "llm":
        lines.append("🤖 Разобрано моделью")
    lines.append(f"✍️ Автор: {escape_md(author_name)}")
    if not is_admin:
        lines.append("")
        lines.append("_Создать задачу может администратор чата._")
    return "\n".join(lines)


def task_line(task: Task, assignee_name: str | None = None) -> str:
    assignee = assignee_name or task.assignee_raw or "не назначен"
    marker = " 🔁" if task.is_recurring else ""
    return (
        f"#{task.id} {escape_md(shorten(task.title, 60))} — {escape_md(assignee)} — "
        f"{format_dt(task.due_ts)}{marker}"
    )


def task_keyboard(task: Task) -> list[dict]:
    return [
        callback_button("✅", payload("tasks", "done", task.id)),
        callback_button("+1 день", payload("tasks", "postpone", task.id, 1)),
        callback_button("📅", payload("tasks", "due", task.id)),
        callback_button("❌", payload("tasks", "cancel", task.id)),
    ]


def tasks_list_text(tasks: list[Task], title: str, names: dict[int, str] | None = None) -> str:
    names = names or {}
    if not tasks:
        return f"{bold(title)}\n\nОткрытых задач нет. 🎉"
    lines = [bold(f"{title} — {len(tasks)} {plural(len(tasks), 'задача', 'задачи', 'задач')}"), ""]
    for task in tasks[:30]:
        lines.append("• " + task_line(task, names.get(task.assignee_id or 0)))
    if len(tasks) > 30:
        lines.append(f"… и ещё {len(tasks) - 30}")
    return "\n".join(lines)


def tasks_list_keyboard(tasks: list[Task]) -> Keyboard:
    kb = Keyboard()
    for task in tasks[:6]:
        kb.row(*task_keyboard(task))
    return kb


def main_menu_keyboard() -> Keyboard:
    kb = Keyboard()
    kb.row(
        callback_button("📋 Мои задачи", payload("tasks", "mine")),
        callback_button("🗂 Все задачи", payload("tasks", "all")),
    )
    kb.row(
        callback_button("📊 Статистика", payload("report", "stats")),
        callback_button("📄 Протокол", payload("protocol", "export")),
    )
    return kb


def reminder_text(task: Task, kind: str, assignee_name: str | None = None) -> str:
    assignee = assignee_name or task.assignee_raw or "не назначен"
    if kind == "overdue":
        head = "⚠️ Просроченная задача"
    else:
        head = "⏰ Скоро срок"
    return (
        f"{bold(head)}\n"
        f"#{task.id} {escape_md(task.title)}\n"
        f"👤 {escape_md(assignee)}\n"
        f"📅 {format_dt(task.due_ts)}"
    )


def task_created_text(task: Task) -> str:
    lines = [bold(f"Задача #{task.id} создана"), f"📌 {escape_md(task.title)}"]
    if task.assignee_id or task.assignee_raw:
        lines.append(f"👤 {escape_md(task.assignee_raw or str(task.assignee_id))}")
    lines.append(f"⏰ {format_dt(task.due_ts)}")
    repeat = repeat_note(task.repeat_rule)
    if repeat:
        lines.append(repeat)
    return "\n".join(lines)


def next_occurrence_text(next_task: Task) -> str:
    """Сообщение о следующем экземпляре повторяющейся задачи."""
    rule = RepeatRule.decode(next_task.repeat_rule)
    return (
        f"🔁 Следующая по повтору: #{next_task.id} — {escape_md(shorten(next_task.title, 60))}\n"
        f"⏰ {format_dt(next_task.due_ts)}" + (f" ({rule.describe()})" if rule else "")
    )
