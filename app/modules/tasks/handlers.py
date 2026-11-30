"""Обработчики модуля задач: команды, кнопки и авто-определение задач."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.core.filters import Command, PayloadPrefix, not_command
from app.core.keyboards import Keyboard, callback_button, parse_payload, payload
from app.db import DRAFT_APPROVED, DRAFT_PENDING, DRAFT_REJECTED, DRAFT_WAIT_ADMIN
from app.domain import parse_due
from app.domain.repeat import parse_repeat
from app.modules.tasks import views

if TYPE_CHECKING:  # pragma: no cover
    from app.modules.tasks.module import TasksModule

log = logging.getLogger(__name__)

STATE_DUE = "tasks:due"


def _author_name(ctx: Any) -> str:
    user = ctx.user
    return user.display_name if user else "неизвестно"


def register_handlers(module: "TasksModule") -> None:
    """Регистрирует все обработчики модуля на его роутере."""
    router = module.router
    service = module.service

    # ---------- команды ----------

    @router.message(Command("tasks", "my"), priority=10)
    async def cmd_my_tasks(ctx: Any) -> None:
        await ctx.clear_state()
        tasks = await service.list_open(ctx.chat_id, assignee_id=ctx.user_id)
        names = await _names_map(ctx, tasks)
        await ctx.reply(
            views.tasks_list_text(tasks, "Мои задачи", names),
            views.tasks_list_keyboard(tasks) if tasks else None,
        )

    @router.message(Command("all"), priority=10)
    async def cmd_all_tasks(ctx: Any) -> None:
        await ctx.clear_state()
        tasks = await service.list_open(ctx.chat_id)
        names = await _names_map(ctx, tasks)
        await ctx.reply(
            views.tasks_list_text(tasks, "Задачи чата", names),
            views.tasks_list_keyboard(tasks) if tasks else None,
        )

    @router.message(Command("done"), priority=10)
    async def cmd_done(ctx: Any) -> None:
        task_id = _first_int(ctx.text)
        if task_id is None:
            await ctx.reply("Укажите номер задачи: `/done 12`")
            return
        task, next_task = await service.complete(task_id)
        if task is None:
            await ctx.reply(f"Задача #{task_id} не найдена.")
            return
        text = f"✅ Задача #{task.id} закрыта: {task.title}"
        if next_task is not None:
            text += "\n\n" + views.next_occurrence_text(next_task)
        await ctx.reply(text)

    @router.message(Command("repeat"), priority=10)
    async def cmd_repeat(ctx: Any) -> None:
        parts = (ctx.text or "").split(maxsplit=2)
        if len(parts) < 3 or not parts[1].lstrip("#").isdigit():
            await ctx.reply(
                "Формат: `/repeat 12 каждый день`\n"
                "Варианты: каждый день, каждую пятницу, каждый месяц, каждые 3 дня, `off` — снять повтор."
            )
            return
        task_id = int(parts[1].lstrip("#"))
        rule_text = parts[2].strip().lower()
        if rule_text in {"off", "нет", "выкл", "снять", "0"}:
            task = await service.set_repeat(task_id, None)
            if task is None:
                await ctx.reply(f"Задача #{task_id} не найдена.")
                return
            await ctx.reply(f"🔁 Повтор у задачи #{task.id} снят.")
            return

        rule = parse_repeat(rule_text)
        if rule is None:
            await ctx.reply("Не понял правило. Примеры: «каждый день», «каждую пятницу», «каждые 2 недели».")
            return
        task = await service.set_repeat(task_id, rule.encode())
        if task is None:
            await ctx.reply(f"Задача #{task_id} не найдена.")
            return
        await ctx.reply(f"🔁 Задача #{task.id} теперь повторяется: {rule.describe()}")

    @router.message(Command("cancel"), priority=10)
    async def cmd_cancel(ctx: Any) -> None:
        task_id = _first_int(ctx.text)
        if task_id is None:
            await ctx.reply("Укажите номер задачи: `/cancel 12`")
            return
        task = await service.cancel(task_id)
        if task is None:
            await ctx.reply(f"Задача #{task_id} не найдена.")
            return
        await ctx.reply(f"❌ Задача #{task.id} отменена.")

    @router.message(Command("due"), priority=10)
    async def cmd_due(ctx: Any) -> None:
        parts = (ctx.text or "").split(maxsplit=2)
        if len(parts) < 3 or not parts[1].lstrip("#").isdigit():
            await ctx.reply("Формат: `/due 12 завтра в 15:00`")
            return
        task_id = int(parts[1].lstrip("#"))
        task, ok = await service.set_due_from_text(task_id, parts[2])
        if not ok:
            await ctx.reply("Не понял срок. Примеры: «завтра в 15:00», «до пятницы», «25.12».")
            return
        assert task is not None
        await ctx.reply(f"📅 Срок задачи #{task.id} обновлён: {task.due_text or '—'}")

    # ---------- ввод нового срока через состояние ----------

    @router.message(Command("menu"), priority=10)
    async def cmd_menu(ctx: Any) -> None:
        await ctx.clear_state()
        await ctx.reply("Главное меню:", views.main_menu_keyboard())

    # ---------- кнопки ----------

    @router.callback(PayloadPrefix("tasks:"), priority=10)
    async def on_callback(ctx: Any) -> None:
        _, action, args = parse_payload(ctx.callback_payload)
        handler = _CALLBACKS.get(action)
        if handler is None:
            await ctx.answer(notification="Неизвестное действие")
            return
        await handler(module, ctx, args)

    async def _approve(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        draft_id = _to_int(args)
        if draft_id is None:
            await ctx.answer(notification="Черновик не найден")
            return
        draft = await ctx.app.drafts.get(draft_id)
        if draft is None:
            await ctx.answer(notification="Черновик не найден")
            return
        if draft.status == DRAFT_APPROVED:
            await ctx.answer(notification="Задача уже создана")
            return
        if draft.status == DRAFT_REJECTED:
            await ctx.answer(notification="Черновик отклонён")
            return
        is_admin = await ctx.is_admin()
        if not is_admin:
            await ctx.answer(notification="Создать задачу может администратор чата")
            return

        task = await service.approve(draft_id)
        if task is None:
            await ctx.answer(notification="Не удалось создать задачу")
            return
        await ctx.edit(views.task_created_text(task))
        await ctx.answer(notification=f"Задача #{task.id} создана")
        if task.assignee_id:
            await ctx.app.notify.notify_assignee(
                task,
                f"👤 Вам назначена задача #{task.id}: {task.title}\n"
                f"⏰ {task.due_text or 'срок не указан'}",
                views.tasks_list_keyboard([task]),
            )

    async def _reject(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        draft_id = _to_int(args)
        if draft_id is None:
            await ctx.answer(notification="Черновик не найден")
            return
        if not await ctx.is_admin():
            await ctx.answer(notification="Отклонить может администратор чата")
            return
        await service.reject(draft_id)
        await ctx.edit("❌ Черновик отклонён — задача не создана.")
        await ctx.answer(notification="Отклонено")

    async def _done(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        task_id = _to_int(args)
        if task_id is None:
            await ctx.answer(notification="Задача не найдена")
            return
        task, next_task = await service.complete(task_id)
        if task is None:
            await ctx.answer(notification="Задача не найдена")
            return
        if next_task is not None:
            await ctx.answer(notification=f"Задача #{task.id} закрыта, создана следующая")
            await ctx.reply(views.next_occurrence_text(next_task))
        else:
            await ctx.answer(notification=f"Задача #{task.id} закрыта")
        await _refresh_list(ctx)

    async def _cancel(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        task_id = _to_int(args)
        if task_id is None:
            await ctx.answer(notification="Задача не найдена")
            return
        task = await service.cancel(task_id)
        if task is None:
            await ctx.answer(notification="Задача не найдена")
            return
        await ctx.answer(notification=f"Задача #{task.id} отменена")
        await _refresh_list(ctx)

    async def _postpone(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        task_id = _to_int(args)
        days = _to_int(args[1:], default=1)
        if task_id is None:
            await ctx.answer(notification="Задача не найдена")
            return
        task = await service.postpone(task_id, days or 1)
        if task is None:
            await ctx.answer(notification="Задача не найдена")
            return
        await ctx.answer(notification=f"Срок перенесён на {days} дн.")
        await _refresh_list(ctx)

    async def _due(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        target_id = _to_int(args)
        if target_id is None:
            await ctx.answer(notification="Не найдено")
            return
        # один и тот же payload используется и для черновика, и для задачи
        draft = await ctx.app.drafts.get(target_id)
        kind = "draft" if draft is not None else "task"
        await ctx.set_state(STATE_DUE, kind=kind, target_id=target_id)
        await ctx.answer()
        await ctx.reply(
            "Когда напомнить? Напишите срок: «завтра в 15:00», «до пятницы», «25.12 10:00».\n"
            "Отмена — /menu"
        )

    async def _mine(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        tasks = await service.list_open(ctx.chat_id, assignee_id=ctx.user_id)
        names = await _names_map(ctx, tasks)
        await ctx.answer()
        await ctx.reply(
            views.tasks_list_text(tasks, "Мои задачи", names),
            views.tasks_list_keyboard(tasks) if tasks else None,
        )

    async def _all(module: "TasksModule", ctx: Any, args: list[str]) -> None:
        tasks = await service.list_open(ctx.chat_id)
        names = await _names_map(ctx, tasks)
        await ctx.answer()
        await ctx.reply(
            views.tasks_list_text(tasks, "Задачи чата", names),
            views.tasks_list_keyboard(tasks) if tasks else None,
        )

    async def _refresh_list(ctx: Any) -> None:
        """Обновляет сообщение со списком задач после действия с кнопкой."""
        if ctx.message is None:
            return
        tasks = await service.list_open(ctx.chat_id)
        names = await _names_map(ctx, tasks)
        await ctx.edit(
            views.tasks_list_text(tasks, "Задачи чата", names),
            views.tasks_list_keyboard(tasks) if tasks else None,
        )

    _CALLBACKS.update(
        {
            "approve": _approve,
            "reject": _reject,
            "done": _done,
            "cancel": _cancel,
            "postpone": _postpone,
            "due": _due,
            "mine": _mine,
            "all": _all,
        }
    )

    # ---------- ввод срока ----------

    @router.message(not_command, priority=20)
    async def due_input(ctx: Any) -> Any:
        state = await ctx.state_name()
        if state != STATE_DUE:
            return False
        data = await ctx.state_data()
        kind = data.get("kind")
        target_id = int(data.get("target_id") or 0)
        due = parse_due(ctx.text, module.settings.timezone)
        if not due.found:
            await ctx.reply("Не понял срок. Примеры: «завтра в 15:00», «до пятницы», «25.12 10:00».")
            return True
        await ctx.clear_state()

        if kind == "task":
            task, ok = await service.set_due_from_text(target_id, ctx.text)
            if not ok or task is None:
                await ctx.reply("Задача не найдена.")
                return True
            await ctx.reply(f"📅 Новый срок задачи #{task.id}: {task.due_text}")
            return True

        draft = await ctx.app.drafts.get(target_id)
        if draft is None:
            await ctx.reply("Черновик не найден.")
            return True
        await ctx.app.drafts.update(target_id, due_ts=due.ts, due_text=due.text)
        draft = await ctx.app.drafts.get(target_id) or draft
        is_admin = await ctx.is_admin()
        await ctx.reply(
            views.draft_text(draft, _author_name(ctx), is_admin),
            views.draft_keyboard(draft, is_admin),
        )
        return True

    # ---------- авто-определение задачи ----------

    @router.message(not_command, priority=500)
    async def detect_task(ctx: Any) -> bool:
        text = (ctx.text or "").strip()
        if len(text) < 5:
            return False
        if ctx.message is not None and ctx.message.is_from_bot:
            return False
        if ctx.chat_id is None:
            return False

        mid = ctx.message.mid if ctx.message else ""
        if await service.find_duplicate(ctx.chat_id, mid):
            return False

        candidate = await service.analyze(text, ctx.chat_id)
        if not candidate.is_task:
            return False

        is_admin = await ctx.is_admin()
        draft = await service.create_draft(
            chat_id=ctx.chat_id,
            author_id=ctx.user_id,
            candidate=candidate,
            is_admin=is_admin,
            message_mid=mid,
        )
        await ctx.reply(
            views.draft_text(draft, _author_name(ctx), is_admin),
            views.draft_keyboard(draft, is_admin),
        )
        return True


# --- вспомогательные функции ---

_CALLBACKS: dict[str, Any] = {}


async def _names_map(ctx: Any, tasks: list) -> dict[int, str]:
    """Сопоставление user_id → имя для красивого вывода."""
    names: dict[int, str] = {}
    for task in tasks:
        if task.assignee_id and task.assignee_id not in names:
            user = await ctx.app.users.get_user(ctx.chat_id, task.assignee_id)
            if user is not None:
                names[task.assignee_id] = user.display_name
    return names


def _first_int(text: str) -> int | None:
    for token in (text or "").split()[1:]:
        cleaned = token.lstrip("#")
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _to_int(args: list[str], default: int | None = None) -> int | None:
    if not args:
        return default
    try:
        return int(args[0])
    except (TypeError, ValueError):
        return default
