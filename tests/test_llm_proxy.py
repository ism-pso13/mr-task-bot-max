"""Тесты выбора прокси в OpenAI-совместимом провайдере.

Сеть не нужна: проверяется, какой коннектор создаётся под настройку LLM_PROXY.
"""

from __future__ import annotations

import pytest
from aiohttp_socks import ProxyConnector

from app.llm.providers.openai_compat import OpenAICompatProvider


def _provider(settings, proxy: str) -> OpenAICompatProvider:
    settings.llm_provider = "openai"
    settings.llm_api_key = "test-key"
    settings.llm_proxy = proxy
    return OpenAICompatProvider(settings)


async def test_socks_proxy_uses_connector(settings):
    provider = _provider(settings, "socks5://127.0.0.1:10808")
    try:
        assert provider._socks is True
        session = await provider._get_session()
        assert isinstance(session.connector, ProxyConnector)
    finally:
        await provider.close()


async def test_http_proxy_stays_plain_session(settings):
    provider = _provider(settings, "http://127.0.0.1:10809")
    try:
        assert provider._socks is False
        session = await provider._get_session()
        assert not isinstance(session.connector, ProxyConnector)
    finally:
        await provider.close()


async def test_no_proxy_is_allowed(settings):
    provider = _provider(settings, "")
    try:
        assert provider.proxy is None
        assert provider._socks is False
    finally:
        await provider.close()


async def test_socks_requires_aiohttp_socks(settings, monkeypatch):
    provider = _provider(settings, "socks5://127.0.0.1:10808")
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def fake_import(name, *args, **kwargs):
        if name == "aiohttp_socks":
            raise ImportError("нет пакета")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", fake_import)
    try:
        with pytest.raises(Exception) as exc_info:
            await provider._get_session()
        assert "aiohttp-socks" in str(exc_info.value)
    finally:
        monkeypatch.undo()
        await provider.close()
