"""Клиент Yandex Vision OCR — распознавание текста на изображениях.

Зачем свой клиент: у бота нет внешних SDK (только aiohttp), а Vision OCR
нужен для картинок из чата — скриншотов переписки и фото документов.

Авторизация: заголовок ``Authorization: Api-Key <ключ>`` плюс каталог в
``x-folder-id``. Ключ и каталог те же, что у Yandex AI Studio (YC_API_KEY,
YC_FOLDER_ID), поэтому отдельного договора и VPN не требуется.

Документация: https://yandex.cloud/ru/docs/vision/ocr/api-ref/TextRecognition/recognize
"""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from app.config import Settings

log = logging.getLogger(__name__)

# Yandex Vision принимает эти форматы; определяем по «магическим» байтам,
# потому что MAX не всегда присылает MIME вместе с файлом.
_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"%PDF-", "application/pdf"),
)


class OcrError(RuntimeError):
    """Ошибка распознавания: сеть, авторизация или неподдерживаемый файл."""


@dataclass(slots=True)
class OcrResult:
    """Что удалось прочитать на картинке."""

    text: str = ""
    language: str = ""
    model: str = ""
    blocks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


def guess_mime(data: bytes, fallback: str = "image/jpeg") -> str:
    """Определяет тип файла по первым байтам."""
    for signature, mime in _SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return fallback


class YandexOcr:
    """Распознавание текста через Yandex Vision OCR."""

    name = "yandex_vision_ocr"

    def __init__(self, settings: Settings, session: aiohttp.ClientSession | None = None) -> None:
        self.endpoint = settings.vision_ocr_endpoint
        self.model = settings.vision_ocr_model
        self.languages = list(settings.vision_languages or ("ru", "en"))
        self.max_bytes = settings.vision_max_bytes
        self.api_key = settings.yandex_api_key
        self.folder_id = settings.yandex_folder_id
        self.timeout = aiohttp.ClientTimeout(total=max(settings.llm_timeout, 30))
        # Прокси намеренно не используется: Яндекс доступен из России напрямую.
        self._session = session
        self._own_session = session is None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.folder_id)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self.timeout)
            self._own_session = True
        return self._session

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Api-Key {self.api_key}",
            "x-folder-id": self.folder_id,
            # Логи запросов в облаке не нужны: там переписка рабочего чата.
            "x-data-logging-enabled": "false",
        }

    async def recognize(self, image: bytes, mime: str | None = None) -> OcrResult:
        """Распознаёт текст на изображении.

        Бросает OcrError, если ключа нет, файл слишком большой/пустой
        или сервис ответил ошибкой.
        """
        if not self.is_configured:
            raise OcrError("Не заданы YC_API_KEY и YC_FOLDER_ID — распознавание недоступно")
        if not image:
            raise OcrError("Пустой файл: распознавать нечего")
        if len(image) > self.max_bytes:
            raise OcrError(
                f"Файл больше {self.max_bytes // (1024 * 1024)} МБ — уменьшите изображение"
            )

        payload = {
            "mimeType": mime or guess_mime(image),
            "languageCodes": self.languages,
            "model": self.model,
            "content": base64.b64encode(image).decode("ascii"),
        }

        session = await self._get_session()
        try:
            async with session.post(self.endpoint, json=payload, headers=self._headers()) as response:
                body = await response.text()
                if response.status >= 400:
                    raise OcrError(f"HTTP {response.status}: {_short(body)}")
        except aiohttp.ClientError as exc:
            raise OcrError(f"Сетевая ошибка Vision OCR: {exc}") from exc
        except TimeoutError as exc:
            raise OcrError("Таймаут распознавания") from exc

        return self._parse(body)

    @staticmethod
    def _parse(body: str) -> OcrResult:
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise OcrError(f"Неожиданный ответ Vision OCR: {_short(body)}") from exc

        result = data.get("result") or {}
        annotation = result.get("textAnnotation") or {}
        text = str(annotation.get("fullText") or "").strip()
        blocks = annotation.get("blocks") or []
        model = str((result.get("model") or {}).get("version") or "")
        language = ""
        if isinstance(blocks, list) and blocks:
            language = str((blocks[0].get("languages") or [{}])[0].get("languageCode") or "")
        return OcrResult(
            text=text,
            language=language,
            model=model,
            blocks=blocks if isinstance(blocks, list) else [],
        )

    async def health(self) -> tuple[bool, str]:
        """Проверка конфигурации без обращения к сети (тратит квоту только вызов)."""
        if not self.is_configured:
            return False, "не заданы YC_API_KEY и YC_FOLDER_ID"
        return True, f"{self.name}: ключ и каталог на месте ({self.endpoint})"

    async def close(self) -> None:
        if self._session is not None and not self._session.closed and self._own_session:
            await self._session.close()
        self._session = None


def _short(text: str, limit: int = 300) -> str:
    return text if len(text) <= limit else text[:limit] + "…"
