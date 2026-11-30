"""Базовые интерфейсы LLM-слоя.

Провайдер — это узкий контракт: извлечь поля задачи из текста и, при желании,
дать свободный ответ. Благодаря этому бот работает и без LLM (эвристики),
и с любой моделью, включая локальную.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(slots=True)
class Extraction:
    """Что LLM вернула по сообщению."""

    is_task: bool = False
    title: str = ""
    assignee: str | None = None
    due_text: str | None = None
    confidence: float = 0.0
    raw: dict = field(default_factory=dict)


@runtime_checkable
class LLMProvider(Protocol):
    """Контракт провайдера."""

    name: str

    async def extract_task(self, text: str, now_iso: str, tz_name: str) -> Extraction | None:
        """Разбирает сообщение. None — если провайдер не умеет/недоступен."""

    async def complete(self, system: str, user: str) -> str:
        """Свободный ответ модели (для будущих модулей)."""

    async def health(self) -> tuple[bool, str]:
        """Проверка доступности: (ok, пояснение)."""

    async def close(self) -> None:
        """Освобождение ресурсов."""


class LLMError(RuntimeError):
    """Ошибка обращения к LLM."""
