"""Провайдер GigaChat (Sber).

Отличия от OpenAI-совместимых API:
  * сначала OAuth: POST /api/v2/oauth с Authorization: Basic <ключ авторизации>;
  * затем обычный /chat/completions с Bearer-токеном;
  * токен живёт ~30 минут, поэтому кэшируем его.

В LLM_API_KEY кладётся ключ авторизации (Client Secret в base64), а не токен.
Модуль исправлен по сравнению с исходным проектом: нет ошибок импорта,
инициализация явная, ошибки не роняют бота.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import uuid
from typing import Any

import aiohttp

from app.config import Settings
from app.llm.base import Extraction, LLMError
from app.llm.prompts import EXTRACT_SYSTEM, EXTRACT_USER
from app.llm.providers.openai_compat import parse_json_object

log = logging.getLogger(__name__)

OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
DEFAULT_BASE = "https://gigachat.devices.sberbank.ru/api/v1"


class GigaChatProvider:
    name = "gigachat"

    def __init__(self, settings: Settings) -> None:
        resolved = settings.resolve_llm()
        self.base_url = (resolved["base_url"] or DEFAULT_BASE).rstrip("/")
        self.model = resolved["model"] or "GigaChat"
        self.auth_key = resolved["api_key"]
        self.scope = "GIGACHAT_API_PERS"
        self.timeout = aiohttp.ClientTimeout(total=settings.llm_timeout)
        self.temperature = settings.llm_temperature
        self._session: aiohttp.ClientSession | None = None
        self._access_token: str = ""
        self._expires_at: float = 0.0

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self.timeout)
        return self._session

    async def _token(self) -> str:
        if self._access_token and time.time() < self._expires_at - 60:
            return self._access_token
        if not self.auth_key:
            raise LLMError("Не задан LLM_API_KEY (ключ авторизации GigaChat)")

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "RqUID": str(uuid.uuid4()),
            "Authorization": f"Basic {self.auth_key}",
        }
        data = {"scope": self.scope}
        session = await self._get_session()
        try:
            async with session.post(OAUTH_URL, headers=headers, data=data) as response:
                body = await response.text()
                if response.status >= 400:
                    raise LLMError(f"GigaChat OAuth HTTP {response.status}: {body[:200]}")
        except aiohttp.ClientError as exc:
            raise LLMError(f"GigaChat OAuth сетевая ошибка: {exc}") from exc

        try:
            payload = json.loads(body)
            self._access_token = payload["access_token"]
            expires_ms = int(payload.get("expires_at", 0))
            self._expires_at = expires_ms / 1000 if expires_ms > 10_000_000_000 else time.time() + 1500
        except (ValueError, KeyError) as exc:
            raise LLMError(f"GigaChat OAuth: неожиданный ответ {body[:200]}") from exc
        return self._access_token

    async def _chat(self, system: str, user: str, json_mode: bool = False) -> str:
        token = await self._token()
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        session = await self._get_session()
        try:
            async with session.post(url, json=payload, headers=headers) as response:
                body = await response.text()
                if response.status >= 400:
                    raise LLMError(f"GigaChat HTTP {response.status}: {body[:300]}")
        except aiohttp.ClientError as exc:
            raise LLMError(f"GigaChat сетевая ошибка: {exc}") from exc

        try:
            data = json.loads(body)
            return data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError) as exc:
            raise LLMError(f"GigaChat: неожиданный ответ {body[:300]}") from exc

    async def extract_task(self, text: str, now_iso: str, tz_name: str) -> Extraction | None:
        user = EXTRACT_USER.format(now=now_iso, tz=tz_name, text=text)
        try:
            raw = await self._chat(EXTRACT_SYSTEM, user, json_mode=True)
        except LLMError as exc:
            log.warning("GigaChat недоступен, остаюсь на эвристиках: %s", exc)
            return None
        data = parse_json_object(raw)
        if data is None:
            return None
        try:
            confidence = float(data.get("confidence", 0) or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        return Extraction(
            is_task=bool(data.get("is_task")),
            title=str(data.get("title") or "").strip(),
            assignee=(str(data["assignee"]).strip() if data.get("assignee") else None),
            due_text=(str(data["due_text"]).strip() if data.get("due_text") else None),
            confidence=max(0.0, min(confidence, 1.0)),
            raw=data,
        )

    async def complete(self, system: str, user: str) -> str:
        return await self._chat(system, user)

    async def health(self) -> tuple[bool, str]:
        try:
            await self._token()
            return True, "GigaChat: токен получен"
        except LLMError as exc:
            return False, str(exc)

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None


def _factory(settings: Settings) -> GigaChatProvider:
    return GigaChatProvider(settings)
