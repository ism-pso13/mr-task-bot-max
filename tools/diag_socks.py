"""Диагностика SOCKS-подключения: показывает реальный тип и текст ошибки."""

import asyncio
import sys

import aiohttp

try:
    from aiohttp_socks import ProxyConnector
except ImportError:
    print("aiohttp_socks не установлен")
    sys.exit(1)

PROXY = "socks5://127.0.0.1:10808"
URL = "https://api.openai.com/v1/models"


async def main() -> None:
    print(f"aiohttp {aiohttp.__version__}")
    try:
        connector = ProxyConnector.from_url(PROXY, rdns=True)
        print(f"connector создан: {type(connector).__name__}")
    except Exception as exc:
        print(f"ERR создания коннектора: {type(exc).__name__}: {exc}")
        return

    async with aiohttp.ClientSession(
        connector=connector, timeout=aiohttp.ClientTimeout(total=25)
    ) as session:
        # Тест 1: GET без ключа
        try:
            async with session.get(URL) as response:
                print(f"GET status={response.status}")
        except Exception as exc:
            print(f"GET ERR: {type(exc).__name__}: {exc!r}")

        # Тест 2: точная копия вызова провайдера (POST, json, proxy=None)
        try:
            async with session.post(
                "https://api.openai.com/v1/chat/completions",
                json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}]},
                headers={"Content-Type": "application/json"},
                proxy=None,
            ) as response:
                print(f"POST status={response.status}")
                print(f"POST body[:160]={(await response.text())[:160]!r}")
        except Exception as exc:
            print(f"POST ERR: {type(exc).__name__}: {exc!r}")


asyncio.run(main())
