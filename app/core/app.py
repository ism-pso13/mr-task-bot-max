"""Сборка приложения: всё соединяется здесь и только здесь.

BotApp — единственный объект, который знают модули. Он даёт доступ к
настройкам, клиенту MAX, репозиториям, LLM, роутеру и планировщику.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.admin import AdminWeb
from app.config import Settings, load_settings
from app.core.context import Context
from app.core.notify import NotifyService
from app.core.plugins import ModuleLoader
from app.core.router import Router
from app.core.scheduler import Scheduler
from app.db import ChatSettingsRepo, Database, DraftRepo, ReminderRepo, StateRepo, TaskRepo, UserRepo
from app.llm import LLMProvider, build_provider
from app.platforms.max.client import MaxAPIError, MaxClient
from app.platforms.max.transport import PollingTransport, WebhookTransport
from app.platforms.max.types import Update

log = logging.getLogger(__name__)


class BotApp:
    """Приложение бота: состояние, сервисы и жизненный цикл."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: MaxClient | None = None,
        database: Database | None = None,
    ) -> None:
        self.settings = settings or load_settings()
        self.client = client or MaxClient(
            token=self.settings.token or "mock-token",
            base_url=self.settings.base_url,
            timeout=self.settings.request_timeout,
            verify_ssl=self.settings.verify_ssl,
            ca_file=self.settings.ca_file or None,
        )
        self.db = database or Database(self.settings.db_path)

        # репозитории
        self.users = UserRepo(self.db)
        self.drafts = DraftRepo(self.db)
        self.tasks = TaskRepo(self.db)
        self.reminders = ReminderRepo(self.db)
        self.states = StateRepo(self.db)
        self.chat_settings = ChatSettingsRepo(self.db)

        # сервисы
        self.llm: LLMProvider = build_provider(self.settings)
        self.notify = NotifyService(self)
        self.router = Router("root")
        self.scheduler = Scheduler(self.settings.timezone)
        self.loader = ModuleLoader(self)

        self.transport: PollingTransport | WebhookTransport | None = None
        self.admin_web: AdminWeb | None = None
        self.started_at: float = 0.0
        self._stopping = asyncio.Event()

    # --- жизненный цикл ---

    async def startup(self) -> None:
        log.info("Запуск MR Task Bot для MAX")
        await self.db.connect()

        if self.settings.token:
            try:
                me = await self.client.me()
                log.info(
                    "Бот авторизован: %s (id=%s)",
                    me.get("name") or me.get("username") or "?",
                    me.get("user_id"),
                )
            except MaxAPIError as exc:
                log.error("Не удалось авторизоваться в MAX: %s", exc)
        else:
            log.warning("MAX_BOT_TOKEN не задан: работаю без подключения к MAX (mock/тесты)")

        await self.loader.load_all()

        commands = self.loader.commands()
        if commands and self.settings.token:
            try:
                await self.client.set_commands(commands)
                log.info("Меню команд обновлено: %d", len(commands))
            except MaxAPIError as exc:
                log.warning("Не удалось обновить меню команд: %s", exc)

        self.scheduler.start()
        self.started_at = time.time()

        if self.settings.admin_web_enabled:
            self.admin_web = AdminWeb(self)
            await self.admin_web.start()

        log.info("Готово. Модули: %s", ", ".join(self.loader.loaded) or "нет")

    async def shutdown(self) -> None:
        log.info("Остановка бота")
        if self.admin_web is not None:
            await self.admin_web.stop()
            self.admin_web = None
        await self.scheduler.stop()
        await self.loader.unload_all()
        if self.transport is not None:
            await self.transport.stop()
        try:
            await self.llm.close()
        except Exception:  # pragma: no cover
            pass
        await self.client.close()
        await self.db.close()
        self._stopping.set()

    # --- обработка событий ---

    async def handle_update(self, update: Update) -> None:
        """Точка входа для транспорта: превращает Update в Context и роутит."""
        if update.message is not None and update.message.is_from_bot:
            # свои сообщения игнорируем, иначе бот ответит сам себе
            if self.client.bot_id and update.message.sender and update.message.sender.user_id == self.client.bot_id:
                return

        ctx = Context(self, update)
        try:
            await ctx.remember_user()
        except Exception:
            log.exception("Не удалось сохранить пользователя")

        handled = False
        try:
            handled = await self.router.dispatch(ctx)
        except Exception:
            log.exception("Ошибка диспетчеризации события %s", update.update_type)

        if not handled:
            await self._fallback(ctx)
        await ctx.finish()

    async def _fallback(self, ctx: Context) -> None:
        """Поведение по умолчанию, если событие никто не обработал."""
        if ctx.update_type == "bot_started":
            await ctx.reply(
                "Привет! Я собираю задачи из сообщений чата.\n\n"
                "Напишите, например: «@Иван завтра в 16:00 пришли отчёт» — "
                "я предложу создать задачу.\n\n/help — что я умею."
            )
            return
        if ctx.update_type == "message_created":
            text = (ctx.text or "").strip()
            if text.startswith("/"):
                await ctx.reply("Не знаю такой команды. Посмотрите /help.")
            # обычные сообщения молча пропускаем: бот не должен спамить

    # --- запуск ---

    async def run(self) -> None:
        """Запускает бота в выбранном режиме и ждёт остановки."""
        await self.startup()
        if self.settings.transport == "webhook":
            self.transport = WebhookTransport(self.client, self.handle_update, self.settings)
        else:
            self.transport = PollingTransport(self.client, self.handle_update, self.settings, self.db)
        await self.transport.start() if isinstance(self.transport, WebhookTransport) else None
        if isinstance(self.transport, PollingTransport):
            self.transport.start()

        try:
            await self._stopping.wait()
        finally:
            await self.shutdown()

    def stop(self) -> None:
        self._stopping.set()

    # --- доступ к сервисам модулей ---

    def tasks_service(self) -> Any:
        """Сервис модуля задач (None, если модуль отключён).

        Нужен админке и тестам, чтобы выполнять действия без мессенджера.
        """
        module = self.loader.loaded.get("tasks")
        return getattr(module, "service", None)

    # --- диагностика ---

    async def health(self) -> dict[str, Any]:
        llm_ok, llm_note = await self.llm.health()
        return {
            "uptime": int(time.time() - self.started_at) if self.started_at else 0,
            "transport": self.settings.transport,
            "modules": self.loader.status(),
            "llm": {"provider": self.llm.name, "ok": llm_ok, "note": llm_note},
        }
