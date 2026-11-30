"""Веб-админка: небольшой HTTP-сервер рядом с ботом.

Зачем: посмотреть задачи и черновики без мессенджера, закрыть зависшую задачу,
одобрить черновик, увидеть состояние модулей и LLM.

Принципы:
  * по умолчанию выключена (ADMIN_WEB_ENABLED=0);
  * без пароля не запускается — это защита от случайно открытой панели;
  * слушает 127.0.0.1, наружу выставлять осознанно;
  * шаблоны — обычные строки с экранированием, без внешних зависимостей.
"""

from __future__ import annotations

import base64
import html
import logging
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from aiohttp import web

from app.db import DRAFT_PENDING, DRAFT_WAIT_ADMIN, STATUS_CANCELED, STATUS_DONE, STATUS_OPEN

if TYPE_CHECKING:  # pragma: no cover
    from app.core.app import BotApp

log = logging.getLogger(__name__)

PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — MR Task Bot</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: -apple-system, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f5f7fb; color: #1c2536; }}
  header {{ background: #2f5597; color: #fff; padding: 14px 22px; display: flex; gap: 18px; align-items: center; flex-wrap: wrap; }}
  header a {{ color: #dbe6ff; text-decoration: none; font-size: 14px; }}
  header a:hover {{ color: #fff; }}
  main {{ padding: 22px; max-width: 1200px; }}
  h1 {{ font-size: 20px; margin: 0 0 16px; }}
  h2 {{ font-size: 16px; margin: 22px 0 10px; }}
  .cards {{ display: flex; gap: 14px; flex-wrap: wrap; }}
  .card {{ background: #fff; border-radius: 10px; padding: 14px 18px; box-shadow: 0 1px 3px rgba(16,24,40,.08); min-width: 150px; }}
  .card b {{ display: block; font-size: 22px; margin-top: 4px; }}
  .muted {{ color: #667085; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; border-radius: 10px; overflow: hidden; box-shadow: 0 1px 3px rgba(16,24,40,.08); }}
  th, td {{ text-align: left; padding: 9px 12px; border-bottom: 1px solid #eef1f6; font-size: 13.5px; vertical-align: top; }}
  th {{ background: #eef3fb; font-weight: 600; }}
  tr:last-child td {{ border-bottom: none; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; }}
  .b-open {{ background: #e7f0ff; color: #1e50a2; }}
  .b-done {{ background: #e6f7ec; color: #147a3d; }}
  .b-cancel {{ background: #fdeaea; color: #a32a2a; }}
  .b-wait {{ background: #fff4e0; color: #9a5b00; }}
  form.inline {{ display: inline; }}
  button {{ font: inherit; font-size: 12.5px; padding: 4px 10px; border-radius: 7px; border: 1px solid #cbd5e1; background: #fff; cursor: pointer; }}
  button:hover {{ background: #f1f5f9; }}
  button.danger {{ border-color: #f0b4b4; color: #a32a2a; }}
  .filters {{ margin-bottom: 14px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
  .filters a {{ font-size: 13px; padding: 4px 10px; border-radius: 999px; background: #e8eef9; color: #2f5597; text-decoration: none; }}
  .filters a.active {{ background: #2f5597; color: #fff; }}
  .flash {{ background: #e6f7ec; color: #147a3d; padding: 9px 14px; border-radius: 8px; margin-bottom: 14px; font-size: 13.5px; }}
  .empty {{ background: #fff; padding: 22px; border-radius: 10px; color: #667085; }}
</style>
</head>
<body>
<header>
  <b>MR Task Bot</b>
  <a href="/">Обзор</a>
  <a href="/tasks">Задачи</a>
  <a href="/drafts">Черновики</a>
  <a href="/modules">Модули</a>
  <a href="/api/health">JSON</a>
</header>
<main>
{body}
</main>
</body>
</html>
"""


def _fmt(ts: int | None, tz: str) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%d.%m.%Y %H:%M")


def _status_badge(status: str) -> str:
    mapping = {
        STATUS_OPEN: ("b-open", "открыта"),
        STATUS_DONE: ("b-done", "закрыта"),
        STATUS_CANCELED: ("b-cancel", "отменена"),
        DRAFT_PENDING: ("b-wait", "черновик"),
        DRAFT_WAIT_ADMIN: ("b-wait", "ждёт админа"),
    }
    css, label = mapping.get(status, ("b-open", status.lower()))
    return f'<span class="badge {css}">{html.escape(label)}</span>'


class AdminWeb:
    """Панель управления ботом."""

    def __init__(self, app: "BotApp") -> None:
        self.app = app
        self.settings = app.settings
        self.tz = self.settings.timezone
        self._runner: web.AppRunner | None = None

    # --- сборка ---

    def build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._auth_middleware])
        app.router.add_get("/", self.page_overview)
        app.router.add_get("/tasks", self.page_tasks)
        app.router.add_get("/drafts", self.page_drafts)
        app.router.add_get("/modules", self.page_modules)
        app.router.add_get("/api/health", self.api_health)
        app.router.add_post("/actions/task/{task_id}/{action}", self.action_task)
        app.router.add_post("/actions/draft/{draft_id}/{action}", self.action_draft)
        return app

    @web.middleware
    async def _auth_middleware(self, request: web.Request, handler: Any) -> web.StreamResponse:
        if request.path == "/api/health" and not self.settings.admin_web_password:
            return await handler(request)

        header = request.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return self._unauthorized()

        try:
            decoded = base64.b64decode(header[6:]).decode("utf-8", "replace")
            user, _, password = decoded.partition(":")
        except Exception:
            return self._unauthorized()

        if user != self.settings.admin_web_user or password != self.settings.admin_web_password:
            log.warning("Админка: неудачный вход (пользователь %r)", user)
            return self._unauthorized()
        return await handler(request)

    @staticmethod
    def _unauthorized() -> web.Response:
        return web.Response(
            status=401,
            text="Требуется авторизация",
            headers={"WWW-Authenticate": 'Basic realm="MR Task Bot admin"'},
        )

    def _render(self, title: str, body: str) -> web.Response:
        return web.Response(
            text=PAGE.format(title=html.escape(title), body=body),
            content_type="text/html",
            charset="utf-8",
        )

    # --- страницы ---

    async def page_overview(self, request: web.Request) -> web.Response:
        health = await self.app.health()
        dm_stats = await self.app.notify.stats()
        rows = await self.app.db.fetchall(
            "SELECT chat_id, COUNT(*) AS total, "
            "SUM(CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END) AS open_count "
            "FROM tasks GROUP BY chat_id ORDER BY total DESC"
        )
        cards = [
            ("Аптайм", f"{health['uptime'] // 60} мин"),
            ("Транспорт", health["transport"]),
            ("LLM", health["llm"]["provider"]),
            ("Модули", str(len(health["modules"]["loaded"]))),
            ("Участники с ЛС", f"{dm_stats['dm_available']} / {dm_stats['users']}"),
        ]
        body = ["<h1>Обзор</h1>", '<div class="cards">']
        for label, value in cards:
            body.append(
                f'<div class="card"><span class="muted">{html.escape(label)}</span>'
                f"<b>{html.escape(str(value))}</b></div>"
            )
        body.append("</div>")

        body.append("<h2>Чаты</h2>")
        if not rows:
            body.append('<div class="empty">Задач пока нет — бот ещё не работал в чатах.</div>')
        else:
            body.append("<table><tr><th>Чат</th><th>Всего задач</th><th>Открытых</th><th></th></tr>")
            for row in rows:
                chat_id = row["chat_id"]
                body.append(
                    f"<tr><td>{chat_id}</td><td>{row['total']}</td><td>{row['open_count'] or 0}</td>"
                    f'<td><a href="/tasks?chat_id={chat_id}">задачи</a></td></tr>'
                )
            body.append("</table>")

        body.append("<h2>Модули</h2>")
        loaded = health["modules"]["loaded"]
        failed = health["modules"]["failed"]
        body.append("<table><tr><th>Модуль</th><th>Версия</th></tr>")
        for name, version in loaded.items():
            body.append(f"<tr><td>{html.escape(name)}</td><td>{html.escape(str(version))}</td></tr>")
        body.append("</table>")
        if failed:
            body.append(
                f'<p class="muted">Не загрузились: {html.escape(", ".join(failed))}</p>'
            )
        body.append(f'<p class="muted">LLM: {html.escape(health["llm"]["note"])}</p>')
        return self._render("Обзор", "\n".join(body))

    async def page_tasks(self, request: web.Request) -> web.Response:
        chat_id = request.query.get("chat_id")
        status = request.query.get("status", STATUS_OPEN)
        if status not in {STATUS_OPEN, STATUS_DONE, STATUS_CANCELED, "all"}:
            status = STATUS_OPEN

        sql = "SELECT * FROM tasks"
        params: list[Any] = []
        clauses = []
        if chat_id and chat_id.lstrip("-").isdigit():
            clauses.append("chat_id = ?")
            params.append(int(chat_id))
        if status != "all":
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY COALESCE(due_ts, 9999999999), id LIMIT 500"
        rows = await self.app.db.fetchall(sql, params)

        flash = request.query.get("flash")
        body = ["<h1>Задачи</h1>"]
        if flash:
            body.append(f'<div class="flash">{html.escape(flash)}</div>')

        base = f"/tasks?chat_id={chat_id}&" if chat_id else "/tasks?"
        body.append('<div class="filters">')
        for key, label in (("OPEN", "Открытые"), ("DONE", "Закрытые"), ("CANCELED", "Отменённые"), ("all", "Все")):
            cls = "active" if key == status else ""
            body.append(f'<a class="{cls}" href="{base}status={key}">{label}</a>')
        body.append("</div>")

        if not rows:
            body.append('<div class="empty">Задач нет.</div>')
            return self._render("Задачи", "\n".join(body))

        body.append(
            "<table><tr><th>#</th><th>Задача</th><th>Исполнитель</th><th>Срок</th>"
            "<th>Статус</th><th>Повтор</th><th>Действия</th></tr>"
        )
        for row in rows:
            task_id = row["id"]
            repeat = "🔁" if row["repeat_rule"] else ""
            actions = []
            if row["status"] == STATUS_OPEN:
                actions.append(self._action_form(task_id, "close", "Закрыть"))
                actions.append(self._action_form(task_id, "cancel", "Отменить", danger=True))
            else:
                actions.append(self._action_form(task_id, "reopen", "Открыть заново"))
            body.append(
                "<tr>"
                f"<td>{task_id}</td>"
                f"<td>{html.escape(row['title'])}</td>"
                f"<td>{html.escape(row['assignee_raw'] or (str(row['assignee_id']) if row['assignee_id'] else '—'))}</td>"
                f"<td>{_fmt(row['due_ts'], self.tz)}</td>"
                f"<td>{_status_badge(row['status'])}</td>"
                f"<td>{repeat}</td>"
                f"<td>{' '.join(actions)}</td>"
                "</tr>"
            )
        body.append("</table>")
        return self._render("Задачи", "\n".join(body))

    async def page_drafts(self, request: web.Request) -> web.Response:
        rows = await self.app.db.fetchall(
            "SELECT * FROM drafts WHERE status IN (?, ?) ORDER BY id DESC LIMIT 200",
            (DRAFT_PENDING, DRAFT_WAIT_ADMIN),
        )
        flash = request.query.get("flash")
        body = ["<h1>Черновики, ждущие решения</h1>"]
        if flash:
            body.append(f'<div class="flash">{html.escape(flash)}</div>')
        if not rows:
            body.append('<div class="empty">Неразобранных черновиков нет.</div>')
            return self._render("Черновики", "\n".join(body))

        body.append(
            "<table><tr><th>#</th><th>Задача</th><th>Исполнитель</th><th>Срок</th>"
            "<th>Статус</th><th>Автор</th><th>Действия</th></tr>"
        )
        for row in rows:
            draft_id = row["id"]
            body.append(
                "<tr>"
                f"<td>{draft_id}</td>"
                f"<td>{html.escape(row['title'])}</td>"
                f"<td>{html.escape(row['assignee_raw'] or '—')}</td>"
                f"<td>{_fmt(row['due_ts'], self.tz)}</td>"
                f"<td>{_status_badge(row['status'])}</td>"
                f"<td>{row['author_id']}</td>"
                f"<td>{self._draft_form(draft_id, 'approve', 'Создать задачу')} "
                f"{self._draft_form(draft_id, 'reject', 'Отклонить', danger=True)}</td>"
                "</tr>"
            )
        body.append("</table>")
        return self._render("Черновики", "\n".join(body))

    async def page_modules(self, request: web.Request) -> web.Response:
        status = self.app.loader.status()
        health = await self.app.health()
        body = ["<h1>Модули</h1>", "<table><tr><th>Модуль</th><th>Версия</th><th>Команды</th></tr>"]
        for name, module in self.app.loader.loaded.items():
            commands = ", ".join("/" + c["name"] for c in module.commands()) or "—"
            body.append(
                f"<tr><td>{html.escape(name)}</td>"
                f"<td>{html.escape(module.manifest.version)}</td>"
                f"<td>{html.escape(commands)}</td></tr>"
            )
        body.append("</table>")
        if status["failed"]:
            body.append("<h2>Ошибки загрузки</h2><table><tr><th>Модуль</th><th>Причина</th></tr>")
            for name, reason in status["failed"].items():
                body.append(f"<tr><td>{html.escape(name)}</td><td>{html.escape(reason)}</td></tr>")
            body.append("</table>")
        body.append(f'<p class="muted">LLM: {html.escape(health["llm"]["note"])}</p>')
        return self._render("Модули", "\n".join(body))

    async def api_health(self, request: web.Request) -> web.Response:
        health = await self.app.health()
        health["dm"] = await self.app.notify.stats()
        health["time"] = int(time.time())
        return web.json_response(health)

    # --- действия ---

    @staticmethod
    def _action_form(task_id: int, action: str, label: str, danger: bool = False) -> str:
        cls = ' class="danger"' if danger else ""
        return (
            f'<form class="inline" method="post" action="/actions/task/{task_id}/{action}">'
            f'<button{cls}>{html.escape(label)}</button></form>'
        )

    @staticmethod
    def _draft_form(draft_id: int, action: str, label: str, danger: bool = False) -> str:
        cls = ' class="danger"' if danger else ""
        return (
            f'<form class="inline" method="post" action="/actions/draft/{draft_id}/{action}">'
            f'<button{cls}>{html.escape(label)}</button></form>'
        )

    # --- доступ к сервису задач ---

    def _tasks_service(self) -> Any:
        """Сервис модуля tasks (None, если модуль отключён)."""
        return self.app.tasks_service()

    async def action_task(self, request: web.Request) -> web.Response:
        try:
            task_id = int(request.match_info["task_id"])
        except (KeyError, ValueError):
            raise web.HTTPBadRequest(text="Неверный номер задачи")

        action = request.match_info.get("action", "")
        task = await self.app.tasks.get(task_id)
        if task is None:
            raise web.HTTPNotFound(text="Задача не найдена")

        service = self._tasks_service()
        flash = ""
        if action == "close":
            next_task = None
            if service is not None:
                _, next_task = await service.complete(task_id)
            else:
                await self.app.tasks.set_status(task_id, STATUS_DONE)
            flash = f"Задача #{task_id} закрыта"
            if next_task is not None:
                flash += f", создана следующая #{next_task.id}"
        elif action == "cancel":
            await self.app.tasks.set_status(task_id, STATUS_CANCELED)
            flash = f"Задача #{task_id} отменена"
        elif action == "reopen":
            await self.app.tasks.set_status(task_id, STATUS_OPEN)
            flash = f"Задача #{task_id} снова открыта"
        else:
            raise web.HTTPBadRequest(text="Неизвестное действие")

        log.info("Админка: %s для задачи #%s", action, task_id)
        raise web.HTTPFound(location=f"/tasks?flash={flash}")

    async def action_draft(self, request: web.Request) -> web.Response:
        try:
            draft_id = int(request.match_info["draft_id"])
        except (KeyError, ValueError):
            raise web.HTTPBadRequest(text="Неверный номер черновика")

        action = request.match_info.get("action", "")
        draft = await self.app.drafts.get(draft_id)
        if draft is None:
            raise web.HTTPNotFound(text="Черновик не найден")

        service = self._tasks_service()
        if action == "approve":
            task = await service.approve(draft_id) if service is not None else None
            flash = f"Из черновика #{draft_id} создана задача #{task.id}" if task else "Не удалось создать задачу"
        elif action == "reject":
            if service is not None:
                await service.reject(draft_id)
            else:
                await self.app.drafts.set_status(draft_id, "REJECTED")
            flash = f"Черновик #{draft_id} отклонён"
        else:
            raise web.HTTPBadRequest(text="Неизвестное действие")

        log.info("Админка: %s для черновика #%s", action, draft_id)
        raise web.HTTPFound(location=f"/drafts?flash={flash}")

    # --- запуск ---

    async def start(self) -> None:
        if not self.settings.admin_web_password:
            log.warning("ADMIN_WEB_ENABLED=1, но ADMIN_WEB_PASSWORD пуст — админка не запущена")
            return
        app = self.build_app()
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.settings.admin_web_host, self.settings.admin_web_port)
        await site.start()
        log.info(
            "Админка: http://%s:%s (пользователь %s)",
            self.settings.admin_web_host,
            self.settings.admin_web_port,
            self.settings.admin_web_user,
        )

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
