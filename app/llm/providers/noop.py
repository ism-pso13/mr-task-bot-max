"""Провайдер-заглушка: работаем только на эвристиках, без внешних запросов."""

from __future__ import annotations

from app.config import Settings
from app.llm.base import Extraction


class NoopProvider:
    """Ничего не вызывает. extract_task возвращает None → остаются эвристики."""

    name = "none"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    async def extract_task(self, text: str, now_iso: str, tz_name: str) -> Extraction | None:
        return None

    async def complete(self, system: str, user: str) -> str:
        return "LLM не подключена (LLM_PROVIDER=none). Работают только эвристики."

    async def health(self) -> tuple[bool, str]:
        return True, "LLM отключена: используются эвристики"

    async def close(self) -> None:
        return None
