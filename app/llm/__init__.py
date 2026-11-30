"""Слой LLM: реестр провайдеров и выбор по настройкам.

Встроенные провайдеры регистрируются при импорте пакета.
Новый провайдер достаточно зарегистрировать через register(name, factory).
"""

from __future__ import annotations

from app.config import Settings
from app.llm import registry
from app.llm.base import Extraction, LLMError, LLMProvider
from app.llm.providers import gigachat, noop, openai_compat

registry.register("none", lambda settings: noop.NoopProvider(settings))
registry.register("deepseek", lambda settings: openai_compat.OpenAICompatProvider(settings, "deepseek"))
registry.register("openai", lambda settings: openai_compat.OpenAICompatProvider(settings, "openai"))
registry.register("openrouter", lambda settings: openai_compat.OpenAICompatProvider(settings, "openrouter"))
registry.register("ollama", lambda settings: openai_compat.OpenAICompatProvider(settings, "ollama"))
registry.register("lmstudio", lambda settings: openai_compat.OpenAICompatProvider(settings, "lmstudio"))
registry.register("openai_compat", lambda settings: openai_compat.OpenAICompatProvider(settings))
registry.register("gigachat", gigachat._factory)


def build_provider(settings: Settings) -> LLMProvider:
    return registry.build(settings)


__all__ = ["Extraction", "LLMError", "LLMProvider", "build_provider", "registry"]
