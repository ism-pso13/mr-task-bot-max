"""Реестр LLM-провайдеров.

Добавить нового провайдера = создать класс с контрактом LLMProvider
и зарегистрировать его здесь (или в своём модуле через llm_registry.register).
"""

from __future__ import annotations

import logging
from typing import Callable

from app.config import Settings
from app.llm.base import LLMError, LLMProvider

log = logging.getLogger(__name__)

Factory = Callable[[Settings], LLMProvider]
_REGISTRY: dict[str, Factory] = {}


def register(name: str, factory: Factory) -> None:
    _REGISTRY[name.lower()] = factory
    log.debug("Зарегистрирован LLM-провайдер: %s", name)


def available() -> list[str]:
    return sorted(_REGISTRY)


def build(settings: Settings) -> LLMProvider:
    """Создаёт провайдера по настройкам. Ошибки не роняют бота."""
    resolved = settings.resolve_llm()
    provider = resolved["provider"] or "none"

    factory = _REGISTRY.get(provider)
    if factory is None:
        # Любое неизвестное имя считаем OpenAI-совместимым эндпоинтом,
        # если задан LLM_BASE_URL. Это позволяет подключать новые модели
        # без правки кода.
        if resolved["base_url"]:
            from app.llm.providers.openai_compat import OpenAICompatProvider

            log.info("Провайдер %r не найден в реестре, использую OpenAI-совместимый", provider)
            return OpenAICompatProvider(settings, name=provider)
        log.warning("LLM-провайдер %r неизвестен и LLM_BASE_URL не задан — работаю на эвристиках", provider)
        factory = _REGISTRY["none"]

    try:
        return factory(settings)
    except LLMError as exc:  # pragma: no cover - защита от ошибок конфигурации
        log.error("Не удалось создать LLM-провайдера %r: %s", provider, exc)
        return _REGISTRY["none"](settings)
