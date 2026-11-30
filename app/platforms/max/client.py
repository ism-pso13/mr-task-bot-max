"""Клиент MAX Bot API.

Документация: https://dev.max.ru/docs-api
Базовый домен: platform-api2.max.ru, токен — в заголовке Authorization без Bearer.

Реализовано без внешних SDK: свой тонкий клиент меньше ломается при обновлениях
и позволяет подстроить поведение (лимиты, ретраи, CA-сертификаты).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from urllib.parse import urljoin

import aiohttp

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://platform-api2.max.ru"


class MaxAPIError(RuntimeError):
    """Ошибка вызова MAX API."""

    def __init__(self, message: str, status: int = 0, code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Throttle:
    """Ограничители частоты MAX: 30 запросов/с на бота и 2 операции/с на чат."""

    def __init__(self, per_key_interval: float = 0.5, global_per_second: int = 25) -> None:
        self.per_key_interval = per_key_interval
        self.global_per_second = global_per_second
        self._next_allowed: dict[str, float] = {}
        self._global_calls: list[float] = []
        self._lock = asyncio.Lock()

    async def acquire(self, key: str | None = None) -> None:
        async with self._lock:
            now = time.monotonic()
            # глобальное окно в 1 секунду, берём с запасом до лимита 30
            self._global_calls = [t for t in self._global_calls if now - t < 1.0]
            wait = 0.0
            if len(self._global_calls) >= self.global_per_second:
                wait = 1.0 - (now - self._global_calls[0])
            if key is not None:
                allowed = self._next_allowed.get(key, 0.0)
                if allowed > now:
                    wait = max(wait, allowed - now)
                self._next_allowed[key] = max(now, allowed) + self.per_key_interval
            if wait > 0:
                await asyncio.sleep(wait)
            self._global_calls.append(time.monotonic())


class MaxClient:
    """Асинхронный клиент MAX Bot API."""

    def __init__(
        self,
        token: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: int = 30,
        verify_ssl: bool = True,
        ca_file: str | None = None,
        session: aiohttp.ClientSession | None = None,
        throttle: Throttle | None = None,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.verify_ssl = verify_ssl
        self.ca_file = ca_file or None
        self.throttle = throttle or Throttle()
        self._session = session
        self._own_session = session is None
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._admins_cache: dict[int, tuple[float, list[dict[str, Any]]]] = {}
        self._bot_id: int = 0

    # --- инфраструктура ---

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = None
            if self.ca_file:
                import ssl

                context = ssl.create_default_context(cafile=self.ca_file)
                connector = aiohttp.TCPConnector(ssl=context)
            self._session = aiohttp.ClientSession(timeout=self._timeout, connector=connector)
            self._own_session = True
        return self._session

    async def close(self) -> None:
        if self._own_session and self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    @property
    def bot_id(self) -> int:
        return self._bot_id

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        *,
        throttle_key: str | None = None,
        retries: int = 2,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Authorization": self.token, "Accept": "application/json"}

        last_error: Exception | None = None
        for attempt in range(retries + 1):
            await self.throttle.acquire(throttle_key)
            try:
                async with self.session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=headers,
                    ssl=self.verify_ssl if not self.ca_file else None,
                ) as response:
                    body = await response.text()
                    if response.status == 429:
                        # лимит запросов: ждём и пробуем снова
                        await asyncio.sleep(1.0 + attempt)
                        last_error = MaxAPIError("Превышен лимит запросов (429)", 429)
                        continue
                    if response.status >= 500:
                        last_error = MaxAPIError(f"Сервер MAX вернул {response.status}", response.status)
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    if response.status >= 400:
                        raise MaxAPIError(f"HTTP {response.status}: {body[:300]}", response.status)
                    if not body:
                        return {}
                    import json as _json

                    try:
                        data = _json.loads(body)
                    except ValueError as exc:
                        raise MaxAPIError(f"Некорректный JSON от MAX: {body[:200]}") from exc
                    if isinstance(data, dict) and data.get("success") is False:
                        raise MaxAPIError(
                            f"MAX API: {data.get('message', 'ошибка')}",
                            response.status,
                            str(data.get("code") or ""),
                        )
                    return data
            except aiohttp.ClientError as exc:
                last_error = MaxAPIError(f"Сетевая ошибка: {exc}")
                await asyncio.sleep(0.5 * (attempt + 1))

        raise last_error or MaxAPIError("Неизвестная ошибка MAX API")

    # --- бот ---

    async def me(self) -> dict[str, Any]:
        data = await self._request("GET", "/me")
        self._bot_id = int(data.get("user_id") or 0)
        return data

    async def set_commands(self, commands: list[dict[str, str]]) -> dict[str, Any]:
        return await self._request("PATCH", "/me/commands", json={"commands": commands})

    # --- обновления ---

    async def get_updates(
        self,
        marker: int | None = None,
        timeout: int = 30,
        limit: int = 100,
        types: list[str] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"timeout": timeout, "limit": limit}
        if marker is not None:
            params["marker"] = marker
        if types:
            params["types"] = ",".join(types)
        return await self._request("GET", "/updates", params=params)

    # --- сообщения ---

    async def send_message(
        self,
        text: str = "",
        chat_id: int | None = None,
        user_id: int | None = None,
        attachments: list[dict[str, Any]] | None = None,
        format: str | None = None,
        notify: bool = True,
        disable_link_preview: bool = False,
    ) -> dict[str, Any]:
        if chat_id is None and user_id is None:
            raise MaxAPIError("Нужно указать chat_id или user_id")
        params: dict[str, Any] = {}
        if chat_id is not None:
            params["chat_id"] = chat_id
            throttle_key = f"chat:{chat_id}"
        else:
            params["user_id"] = user_id
            throttle_key = f"user:{user_id}"
        if disable_link_preview:
            params["disable_link_preview"] = "true"

        body: dict[str, Any] = {"text": text[:4000], "notify": notify}
        if attachments:
            body["attachments"] = attachments
        if format:
            body["format"] = format
        return await self._request("POST", "/messages", params=params, json=body, throttle_key=throttle_key)

    async def edit_message(
        self,
        message_id: str,
        text: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        format: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if text is not None:
            body["text"] = text[:4000]
        if attachments is not None:
            body["attachments"] = attachments
        if format:
            body["format"] = format
        return await self._request("PUT", "/messages", params={"message_id": message_id}, json=body)

    async def delete_message(self, message_id: str) -> dict[str, Any]:
        return await self._request("DELETE", "/messages", params={"message_id": message_id})

    async def answer_callback(
        self,
        callback_id: str,
        notification: str | None = None,
        message: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Ответ на нажатие кнопки: всплывающее уведомление и/или новое сообщение."""
        body: dict[str, Any] = {}
        if notification:
            body["notification"] = notification[:4000]
        if message:
            body["message"] = message
        return await self._request(
            "POST", "/answers", params={"callback_id": callback_id}, json=body, throttle_key="answers"
        )

    # --- чаты ---

    async def get_chat(self, chat_id: int) -> dict[str, Any]:
        return await self._request("GET", f"/chats/{chat_id}")

    async def get_admins(self, chat_id: int, ttl: float = 60.0) -> list[dict[str, Any]]:
        cached = self._admins_cache.get(chat_id)
        now = time.monotonic()
        if cached and now - cached[0] < ttl:
            return cached[1]
        try:
            data = await self._request("GET", f"/chats/{chat_id}/members/admins")
            admins = list(data.get("members") or [])
        except MaxAPIError as exc:
            log.warning("Не удалось получить админов чата %s: %s", chat_id, exc)
            admins = []
        self._admins_cache[chat_id] = (now, admins)
        return admins

    def invalidate_admins_cache(self, chat_id: int | None = None) -> None:
        if chat_id is None:
            self._admins_cache.clear()
        else:
            self._admins_cache.pop(chat_id, None)

    async def get_members(self, chat_id: int, count: int = 100, marker: int | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"count": count}
        if marker is not None:
            params["marker"] = marker
        return await self._request("GET", f"/chats/{chat_id}/members", params=params)

    async def send_action(self, chat_id: int, action: str = "typing_on") -> dict[str, Any]:
        return await self._request("POST", f"/chats/{chat_id}/actions", json={"action": action})

    # --- подписки (webhook) ---

    async def subscribe(
        self,
        url: str,
        update_types: list[str] | None = None,
        secret: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"url": url}
        if update_types:
            body["update_types"] = update_types
        if secret:
            body["secret"] = secret
        return await self._request("POST", "/subscriptions", json=body)

    async def get_subscriptions(self) -> dict[str, Any]:
        return await self._request("GET", "/subscriptions")

    async def unsubscribe(self, url: str) -> dict[str, Any]:
        return await self._request("DELETE", "/subscriptions", params={"url": url})

    # --- файлы ---

    async def upload_media(self, kind: str, filename: str, data: bytes) -> dict[str, Any]:
        """Трёхшаговая загрузка: получить URL → PUT файла → получить token."""
        upload_info = await self._request("POST", "/uploads", params={"type": kind})
        upload_url = upload_info.get("url")
        if not upload_url:
            raise MaxAPIError("MAX не вернул URL для загрузки файла")

        form = aiohttp.FormData()
        form.add_field("data", data, filename=filename)
        # MAX принимает файл на выданный URL методом PUT (multipart, поле data)
        async with self.session.put(upload_url, data=form) as response:
            body = await response.text()
            if response.status >= 400:
                raise MaxAPIError(f"Ошибка загрузки файла: HTTP {response.status} {body[:200]}", response.status)
            import json as _json

            try:
                return _json.loads(body)
            except ValueError:
                return {}

    async def send_file(
        self,
        filename: str,
        data: bytes,
        caption: str = "",
        chat_id: int | None = None,
        user_id: int | None = None,
        keyboard: list[list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Загружает файл и отправляет его сообщением."""
        uploaded = await self.upload_media("file", filename, data)
        token = uploaded.get("token")
        if not token:
            raise MaxAPIError("MAX не вернул token загруженного файла")
        attachments: list[dict[str, Any]] = [{"type": "file", "payload": {"token": token}}]
        if keyboard:
            attachments.append({"type": "inline_keyboard", "payload": {"buttons": keyboard}})
        return await self.send_message(
            text=caption, chat_id=chat_id, user_id=user_id, attachments=attachments
        )

    async def download(self, url: str) -> bytes:
        async with self.session.get(url, headers={"Authorization": self.token}) as response:
            if response.status >= 400:
                raise MaxAPIError(f"Не удалось скачать файл: HTTP {response.status}", response.status)
            return await response.read()
