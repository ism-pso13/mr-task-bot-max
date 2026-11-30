"""Настройки приложения: читаются из окружения и .env.

Принцип: ничего не хардкодим в коде, всё настраивается через .env.
Список переменных с описанием — в .env.example.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "var" / "bot.db"


def _str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None or value.strip() == "" else value.strip()


def _int(name: str, default: int) -> int:
    try:
        return int(_str(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(_str(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    value = _str(name, "").lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on", "да"}


def _list_int(name: str) -> tuple[int, ...]:
    raw = _str(name)
    if not raw:
        return ()
    result = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            result.append(int(part))
    return tuple(result)


def _list_str(name: str) -> tuple[str, ...]:
    raw = _str(name)
    if not raw:
        return ()
    return tuple(p.strip() for p in raw.replace(";", ",").split(",") if p.strip())


# Предустановки LLM: достаточно указать LLM_PROVIDER=deepseek, остальное подставится.
# Любой другой провайдер, совместимый с OpenAI /chat/completions, задаётся через
# LLM_PROVIDER=openai_compat + LLM_BASE_URL + LLM_MODEL.
LLM_PRESETS: dict[str, dict[str, str]] = {
    "none": {},
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-4o-mini"},
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "llama3.1"},
    "lmstudio": {"base_url": "http://localhost:1234/v1", "model": "local-model"},
    "gigachat": {"base_url": "https://gigachat.devices.sberbank.ru/api/v1", "model": "GigaChat"},
    # Yandex AI Studio: доступен из РФ без VPN, оплата российской картой.
    # Модель указывается коротко (yandexgpt-lite/latest), каталог подставится из YC_FOLDER_ID.
    "yandex": {
        "base_url": "https://llm.api.cloud.yandex.net/v1",
        "model": "yandexgpt-lite/latest",
    },
}


@dataclass(slots=True)
class Settings:
    """Все настройки бота в одном объекте."""

    # --- MAX ---
    token: str = ""
    base_url: str = "https://platform-api2.max.ru"
    transport: str = "polling"  # polling | webhook
    poll_timeout: int = 30
    poll_limit: int = 100
    request_timeout: int = 30
    verify_ssl: bool = True
    ca_file: str = ""

    # --- webhook ---
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8080
    webhook_path: str = "/max/webhook"
    webhook_secret: str = ""
    webhook_public_url: str = ""

    # --- инфраструктура ---
    db_path: Path = DEFAULT_DB
    timezone: str = "Europe/Moscow"
    log_level: str = "INFO"
    modules_enabled: tuple[str, ...] = ()
    modules_disabled: tuple[str, ...] = ()
    plugins_dir: Path = BASE_DIR / "plugins"
    assets_dir: Path = BASE_DIR / "assets"
    out_dir: Path = BASE_DIR / "var" / "out"

    # --- LLM ---
    llm_provider: str = "none"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout: int = 30
    llm_temperature: float = 0.0
    llm_min_confidence: float = 0.55
    # Прокси для запросов к LLM (например, http://127.0.0.1:10809).
    # Нужен, когда провайдер недоступен из региона напрямую.
    llm_proxy: str = ""

    # --- Yandex AI Studio (Россия, без VPN) ---
    # Каталог и API-ключ нужны и для текста, и для распознавания картинок.
    yandex_folder_id: str = ""
    yandex_api_key: str = ""

    # --- машинное зрение (распознавание изображений, не генерация) ---
    # Работает, когда заданы YC_API_KEY и YC_FOLDER_ID.
    vision_enabled: bool = True
    vision_ocr_endpoint: str = "https://ocr.api.cloud.yandex.net/ocr/v1/recognizeText"
    vision_ocr_model: str = "page"
    vision_languages: tuple[str, ...] = ("ru", "en")
    # Ограничения, чтобы не отправить в API случайно огромный файл.
    vision_max_bytes: int = 10 * 1024 * 1024
    vision_max_chars: int = 2000

    # --- поведение ---
    remind_at: str = "09:00"
    quiet_from: int = 22
    quiet_to: int = 7
    due_check_interval: int = 60
    due_catchup_minutes: int = 5
    admin_review_minutes: int = 60
    admin_ids: tuple[int, ...] = ()
    strict_mentions: bool = False

    # --- уведомления ---
    dm_reminders: bool = True          # писать исполнителю в личку, если возможно
    dm_fallback_to_chat: bool = True   # если личка недоступна — писать в чат

    # --- веб-админка ---
    admin_web_enabled: bool = False
    admin_web_host: str = "127.0.0.1"
    admin_web_port: int = 8090
    admin_web_user: str = "admin"
    admin_web_password: str = ""

    # --- протокол ---
    protocol_max_rows: int = 5000

    extra: dict = field(default_factory=dict)

    # ---- удобные свойства ----

    @property
    def is_configured(self) -> bool:
        """Есть ли токен (без него работаем только в mock-режиме)."""
        return bool(self.token)

    def resolve_llm(self) -> dict[str, str]:
        """Возвращает итоговые base_url/model с учётом предустановок."""
        provider = self.llm_provider.lower().strip() or "none"
        preset = LLM_PRESETS.get(provider, {})
        model = self.llm_model or preset.get("model", "")
        # У Яндекса модель адресуется вместе с каталогом: gpt://<folder>/<model>.
        if provider == "yandex" and model and not model.startswith("gpt://") and self.yandex_folder_id:
            model = f"gpt://{self.yandex_folder_id}/{model}"
        return {
            "provider": provider,
            "base_url": (self.llm_base_url or preset.get("base_url", "")).rstrip("/"),
            "model": model,
            # Для Яндекса ключ можно держать в YC_API_KEY — он же нужен для OCR.
            "api_key": self.llm_api_key or (self.yandex_api_key if provider == "yandex" else ""),
        }

    @property
    def vision_ready(self) -> bool:
        """Есть ли всё для распознавания картинок (ключ и каталог Яндекса)."""
        return bool(self.vision_enabled and self.yandex_api_key and self.yandex_folder_id)

    def is_admin_override(self, user_id: int) -> bool:
        return user_id in self.admin_ids

    def ensure_dirs(self) -> None:
        for path in (self.db_path.parent, self.out_dir, self.plugins_dir):
            path.mkdir(parents=True, exist_ok=True)


def load_settings(env_file: str | os.PathLike[str] | None = None) -> Settings:
    """Загружает .env и собирает Settings."""
    load_dotenv(dotenv_path=env_file or (BASE_DIR / ".env"), override=False)

    db_raw = _str("BOT_DB_PATH", str(DEFAULT_DB))
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    settings = Settings(
        token=_str("MAX_BOT_TOKEN"),
        base_url=_str("MAX_API_BASE_URL", "https://platform-api2.max.ru").rstrip("/"),
        transport=_str("BOT_TRANSPORT", "polling").lower(),
        poll_timeout=_int("POLL_TIMEOUT", 30),
        poll_limit=_int("POLL_LIMIT", 100),
        request_timeout=_int("HTTP_TIMEOUT", 30),
        verify_ssl=_bool("MAX_VERIFY_SSL", True),
        ca_file=_str("MAX_CA_FILE"),
        webhook_host=_str("WEBHOOK_HOST", "0.0.0.0"),
        webhook_port=_int("WEBHOOK_PORT", 8080),
        webhook_path=_str("WEBHOOK_PATH", "/max/webhook"),
        webhook_secret=_str("WEBHOOK_SECRET"),
        webhook_public_url=_str("WEBHOOK_PUBLIC_URL"),
        db_path=db_path,
        timezone=_str("BOT_TIMEZONE", "Europe/Moscow"),
        log_level=_str("LOG_LEVEL", "INFO").upper(),
        modules_enabled=_list_str("MODULES_ENABLED"),
        modules_disabled=_list_str("MODULES_DISABLED"),
        plugins_dir=BASE_DIR / _str("PLUGINS_DIR", "plugins"),
        out_dir=BASE_DIR / _str("OUT_DIR", "var/out"),
        llm_provider=_str("LLM_PROVIDER", "none"),
        llm_base_url=_str("LLM_BASE_URL"),
        llm_api_key=_str("LLM_API_KEY"),
        llm_model=_str("LLM_MODEL"),
        llm_timeout=_int("LLM_TIMEOUT", 30),
        llm_temperature=_float("LLM_TEMPERATURE", 0.0),
        llm_min_confidence=_float("LLM_MIN_CONFIDENCE", 0.55),
        llm_proxy=_str("LLM_PROXY"),
        yandex_folder_id=_str("YC_FOLDER_ID"),
        yandex_api_key=_str("YC_API_KEY"),
        vision_enabled=_bool("VISION_ENABLED", True),
        vision_ocr_endpoint=_str("VISION_OCR_ENDPOINT", "https://ocr.api.cloud.yandex.net/ocr/v1/recognizeText"),
        vision_ocr_model=_str("VISION_OCR_MODEL", "page"),
        vision_languages=_list_str("VISION_LANGUAGES") or ("ru", "en"),
        vision_max_bytes=_int("VISION_MAX_BYTES", 10 * 1024 * 1024),
        vision_max_chars=_int("VISION_MAX_CHARS", 2000),
        remind_at=_str("REMIND_AT", "09:00"),
        quiet_from=_int("QUIET_FROM", 22),
        quiet_to=_int("QUIET_TO", 7),
        due_check_interval=_int("DUE_CHECK_INTERVAL", 60),
        due_catchup_minutes=_int("DUE_CATCHUP_MINUTES", 5),
        admin_review_minutes=_int("ADMIN_REVIEW_MINUTES", 60),
        admin_ids=_list_int("BOT_ADMIN_IDS"),
        strict_mentions=_bool("STRICT_MENTIONS", False),
        dm_reminders=_bool("DM_REMINDERS", True),
        dm_fallback_to_chat=_bool("DM_FALLBACK_TO_CHAT", True),
        admin_web_enabled=_bool("ADMIN_WEB_ENABLED", False),
        admin_web_host=_str("ADMIN_WEB_HOST", "127.0.0.1"),
        admin_web_port=_int("ADMIN_WEB_PORT", 8090),
        admin_web_user=_str("ADMIN_WEB_USER", "admin"),
        admin_web_password=_str("ADMIN_WEB_PASSWORD"),
        protocol_max_rows=_int("PROTOCOL_MAX_ROWS", 5000),
    )
    settings.ensure_dirs()
    return settings
