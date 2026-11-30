"""Универсальный провайдер для любого OpenAI-совместимого API.

Один класс закрывает DeepSeek, OpenAI, OpenRouter, Ollama, LM Studio,
vLLM и десятки других серверов: достаточно base_url + model + ключ.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import aiohttp

from app.config import Settings
from app.llm.base import Extraction, LLMError
from app.llm.prompts import EXTRACT_SYSTEM, EXTRACT_USER, FREE_SYSTEM

log = logging.getLogger(__name__)

_JSON_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def parse_json_object(raw: str) -> dict[str, Any] | None:
    """Достаёт JSON-объект из ответа модели (в т.ч. из markdown-блока)."""
    if not raw:
        return None
    text = _JSON_FENCE.sub("", raw.strip())
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except ValueError:
        pass
    # Фолбэк: вырезаем первый {...}
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else None
        except ValueError:
            return None
    return None


class OpenAICompatProvider:
    """Провайдер по протоколу OpenAI /chat/completions."""

    def __init__(self, settings: Settings, name: str | None = None) -> None:
        resolved = settings.resolve_llm()
        self.name = name or resolved["provider"] or "openai_compat"
        self.base_url = resolved["base_url"].rstrip("/")
        self.model = resolved["model"]
        self.api_key = resolved["api_key"]
        self.timeout = aiohttp.ClientTimeout(total=settings.llm_timeout)
        self.temperature = settings.llm_temperature
        # Прокси нужен, если провайдер недоступен из региона напрямую
        # (например, OpenAI отвечает 403 unsupported_country_region_territory).
        # Поддерживаются http(s):// и socks5:// — вторые через aiohttp-socks.
        self.proxy = (settings.llm_proxy or "").strip() or None
        self._socks = bool(self.proxy and self.proxy.lower().startswith(("socks4", "socks5")))
        self._session: aiohttp.ClientSession | None = None
        if not self.base_url:
            raise LLMError("Не задан LLM_BASE_URL для OpenAI-совместимого провайдера")

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            if self._socks:
                try:
                    from aiohttp_socks import ProxyConnector
                except ImportError as exc:  # pragma: no cover - зависит от окружения
                    raise LLMError(
                        "Для SOCKS-прокси нужен пакет aiohttp-socks: "
                        "pip install aiohttp-socks"
                    ) from exc
                connector = ProxyConnector.from_url(self.proxy, rdns=True)
                self._session = aiohttp.ClientSession(
                    timeout=self.timeout, connector=connector
                )
            else:
                self._session = aiohttp.ClientSession(timeout=self.timeout)
        return self._session

    async def _chat(self, system: str, user: str, json_mode: bool = False) -> str:
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        session = await self._get_session()
        try:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                # Для SOCKS прокси уже в коннекторе — параметр был бы конфликтом
                proxy=None if self._socks else self.proxy,
            ) as response:
                body = await response.text()
                if response.status >= 400:
                    raise LLMError(f"HTTP {response.status}: {body[:300]}")
        except aiohttp.ClientError as exc:
            raise LLMError(f"Сетевая ошибка LLM: {exc}") from exc
        except TimeoutError as exc:
            raise LLMError("Таймаут запроса к LLM") from exc

        try:
            data = json.loads(body)
            return data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError) as exc:
            raise LLMError(f"Неожиданный ответ LLM: {body[:300]}") from exc

    async def extract_task(self, text: str, now_iso: str, tz_name: str) -> Extraction | None:
        user = EXTRACT_USER.format(now=now_iso, tz=tz_name, text=text)
        try:
            raw = await self._chat(EXTRACT_SYSTEM, user, json_mode=True)
        except LLMError as exc:
            log.warning("LLM (%s) недоступна, остаюсь на эвристиках: %s", self.name, exc)
            return None
        data = parse_json_object(raw)
        if data is None:
            log.warning("LLM вернула не-JSON: %r", raw[:200])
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
        return await self._chat(system or FREE_SYSTEM, user)

    async def health(self) -> tuple[bool, str]:
        try:
            answer = await self._chat("Отвечай одним словом.", "Скажи: ok")
            return True, f"{self.name}: {answer.strip()[:60]}"
        except LLMError as exc:
            return False, str(exc)

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None
