"""Записывает ключ LLM в .env, не печатая его.

Ключ читается из stdin, поэтому не попадает в историю команд и в логи.
Использование:
    Get-Content key.txt | .venv\\Scripts\\python.exe tools\\set_llm_key.py
или
    echo sk-... | .venv\\Scripts\\python.exe tools\\set_llm_key.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"


def mask(key: str) -> str:
    """Маска для отчёта: видно только начало и конец."""
    if len(key) <= 12:
        return "***"
    return f"{key[:7]}…{key[-4:]}"


def main() -> int:
    key = sys.stdin.read().strip()
    if not key:
        print("Ключ не передан в stdin")
        return 1
    if not key.startswith("sk-"):
        print("Предупреждение: ключ не похож на OpenAI (ожидается префикс sk-)")

    if not ENV.exists():
        print(f"Нет файла {ENV} — сначала скопируйте .env.example в .env")
        return 1

    lines = ENV.read_text(encoding="utf-8").splitlines()
    updates = {
        "LLM_PROVIDER": "openai",
        "LLM_API_KEY": key,
        "LLM_MODEL": "gpt-4o-mini",
    }

    seen: set[str] = set()
    result: list[str] = []
    for line in lines:
        stripped = line.strip()
        replaced = False
        for name, value in updates.items():
            if stripped.startswith(f"{name}="):
                result.append(f"{name}={value}")
                seen.add(name)
                replaced = True
                break
        if not replaced:
            result.append(line)

    for name, value in updates.items():
        if name not in seen:
            result.append(f"{name}={value}")

    ENV.write_text("\n".join(result) + "\n", encoding="utf-8")

    print("Записано в .env:")
    print("  LLM_PROVIDER=openai")
    print(f"  LLM_API_KEY={mask(key)}")
    print("  LLM_MODEL=gpt-4o-mini")
    print(f"Файл: {ENV}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
