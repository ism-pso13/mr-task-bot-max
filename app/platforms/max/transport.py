"""Транспорт получения событий: Long Polling (разработка) и Webhook (прод).

MAX: Long Polling нельзя использовать одновременно с Webhook.
Для продакшена документация рекомендует именно Webhook (HTTPS, порт 443,
доверенный сертификат, ответ 200 быстрее 30 секунд).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from aiohttp import web

from app.config import Settings
from app.platforms.max.client import MaxAPIError, MaxClient
from app.platforms.max.types import Update, parse_update

log = logging.getLogger(__name__)

UpdateHandler = Callable[[Update], Awaitable[None]]


class PollingTransport:
    """Long Polling через GET /updates с сохранением marker в БД."""

    def __init__(
        self,
        client: MaxClient,
        handler: UpdateHandler,
        settings: Settings,
        marker_store=None,
    ) -> None:
        self.client = client
        self.handler = handler
        self.settings = settings
        self.marker_store = marker_store  # объект с get_meta/set_meta
        self._running = False
        self._task: asyncio.Task | None = None
        self._marker: int | None = None

    async def _load_marker(self) -> int | None:
        if self.marker_store is None:
            return None
        try:
            raw = await self.marker_store.get_meta("poll_marker")
            return int(raw) if raw else None
        except (TypeError, ValueError):
            return None

    async def _save_marker(self, marker: int) -> None:
        if self.marker_store is None:
            return
        try:
            await self.marker_store.set_meta("poll_marker", str(marker))
        except Exception as exc:  # pragma: no cover - БД не должна ронять цикл
            log.warning("Не удалось сохранить marker: %s", exc)

    async def run(self) -> None:
        self._running = True
        self._marker = await self._load_marker()
        log.info("Long Polling запущен (marker=%s)", self._marker)
        backoff = 1.0

        while self._running:
            try:
                data = await self.client.get_updates(
                    marker=self._marker,
                    timeout=self.settings.poll_timeout,
                    limit=self.settings.poll_limit,
                )
                backoff = 1.0
                updates = data.get("updates") or []
                for raw in updates:
                    if not isinstance(raw, dict):
                        continue
                    update = parse_update(raw)
                    try:
                        await self.handler(update)
                    except Exception:  # обработчик не должен ломать цикл
                        log.exception("Ошибка обработки события %s", update.update_type)
                marker = data.get("marker")
                if marker is not None:
                    self._marker = int(marker)
                    await self._save_marker(self._marker)
            except asyncio.CancelledError:
                raise
            except MaxAPIError as exc:
                log.warning("Long Polling: %s — повтор через %.0f c", exc, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except Exception as exc:  # pragma: no cover
                log.exception("Неожиданная ошибка Long Polling: %s", exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

        log.info("Long Polling остановлен")

    def start(self) -> asyncio.Task:
        self._task = asyncio.create_task(self.run(), name="max-polling")
        return self._task

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None


class WebhookTransport:
    """HTTP-сервер для приёма событий MAX (production-режим)."""

    def __init__(self, client: MaxClient, handler: UpdateHandler, settings: Settings) -> None:
        self.client = client
        self.handler = handler
        self.settings = settings
        self._runner: web.AppRunner | None = None
        self._tasks: set[asyncio.Task] = set()

    def build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_post(self.settings.webhook_path, self._handle_request)
        app.router.add_get("/health", lambda _request: web.json_response({"status": "ok"}))
        return app

    async def _handle_request(self, request: web.Request) -> web.Response:
        secret = self.settings.webhook_secret
        if secret:
            received = request.headers.get("X-Max-Bot-Api-Secret") or request.headers.get(
                "X-Max-Bot-Api-Secret-Key"
            )
            if received != secret:
                log.warning("Webhook: неверный секрет, запрос отклонён")
                return web.json_response({"ok": False}, status=403)

        try:
            payload = await request.json()
        except ValueError:
            return web.json_response({"ok": False}, status=400)

        update = parse_update(payload if isinstance(payload, dict) else {})
        # MAX ждёт 200 в течение 30 секунд: отвечаем сразу, обрабатываем в фоне
        task = asyncio.create_task(self._process(update))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return web.json_response({"ok": True})

    async def _process(self, update: Update) -> None:
        try:
            await self.handler(update)
        except Exception:
            log.exception("Ошибка обработки webhook-события %s", update.update_type)

    async def start(self) -> None:
        app = self.build_app()
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.settings.webhook_host, self.settings.webhook_port)
        await site.start()
        log.info(
            "Webhook слушает http://%s:%s%s",
            self.settings.webhook_host,
            self.settings.webhook_port,
            self.settings.webhook_path,
        )

        if self.settings.webhook_public_url:
            try:
                await self.client.subscribe(
                    self.settings.webhook_public_url,
                    secret=self.settings.webhook_secret or None,
                )
                log.info("Подписка на webhook оформлена: %s", self.settings.webhook_public_url)
            except MaxAPIError as exc:
                log.error("Не удалось оформить подписку на webhook: %s", exc)

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
