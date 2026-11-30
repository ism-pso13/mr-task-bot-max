"""Плагин «Картинки»: скриншот или фото → текст → черновик задачи.

Зачем: половина поручений в рабочих чатах приходит картинкой — скриншот
переписки, фото записки, снимок таблицы. Такой текст бот раньше не видел.

Как работает:
  1. в сообщении есть вложение-изображение;
  2. файл скачивается через MAX Bot API;
  3. Yandex Vision OCR распознаёт текст (Россия, без VPN, оплата картой РФ);
  4. текст уходит в обычный разбор задач — эвристики + LLM, если подключена;
  5. если это задача, бот показывает карточку-черновик с кнопками.

Модуль ничего не генерирует: только читает изображения.
Отключается через MODULES_DISABLED=vision_yandex или VISION_ENABLED=0.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.plugins import Manifest, Module
from app.modules.tasks import views
from app.vision import OcrError, YandexOcr

log = logging.getLogger(__name__)

MANIFEST = Manifest(
    name="vision_yandex",
    title="Распознавание картинок",
    version="1.0.0",
    description="Читает скриншоты и фото через Yandex Vision OCR и предлагает задачу",
    default_enabled=True,
    requires=("tasks",),
    commands=(),
)

# MAX называет изображения по-разному в зависимости от типа сообщения.
IMAGE_TYPES = frozenset({"image", "photo", "picture", "sticker"})
# Ключи, в которых MAX кладёт ссылку на файл.
URL_KEYS = ("url", "src", "base_url", "photo")


def _image_payload(message: Any) -> dict[str, Any] | None:
    """Возвращает payload первого изображения в сообщении."""
    for attachment in getattr(message, "attachments", []) or []:
        if not isinstance(attachment, dict):
            continue
        if str(attachment.get("type")) not in IMAGE_TYPES:
            continue
        payload = attachment.get("payload") or {}
        if isinstance(payload, dict) and _image_url(payload):
            return payload
    return None


def _image_url(payload: dict[str, Any]) -> str:
    """Достаёт ссылку на изображение из payload вложения."""
    for key in URL_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.startswith("http"):
            return value
    # Некоторые события присылают набор размеров: {"photos": {"photo_1280": "..."}}
    photos = payload.get("photos")
    if isinstance(photos, dict):
        for value in photos.values():
            if isinstance(value, str) and value.startswith("http"):
                return value
    return ""


def _author_name(ctx: Any) -> str:
    user = ctx.user
    return user.display_name if user else "неизвестно"


def _has_image(ctx: Any) -> bool:
    """Фильтр: в сообщении есть изображение (доступен ли url — проверит обработчик)."""
    message = ctx.message
    if message is None:
        return False
    return any(
        isinstance(a, dict) and str(a.get("type")) in IMAGE_TYPES
        for a in getattr(message, "attachments", []) or []
    )


class VisionModule(Module):
    """Распознавание изображений и передача текста в задачи."""

    manifest = MANIFEST

    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self.ocr = YandexOcr(app.settings)

    async def setup(self) -> None:
        if not self.settings.vision_ready:
            log.info(
                "vision_yandex: YC_API_KEY/YC_FOLDER_ID не заданы — картинки не распознаются"
            )
            return

        @self.router.message(_has_image, priority=100)
        async def on_image(ctx: Any) -> bool:
            return await self._handle_image(ctx)

        log.debug("vision_yandex: обработчик картинок зарегистрирован")

    async def _handle_image(self, ctx: Any) -> bool:
        """Основная логика: картинка → текст → черновик. True — событие обработано."""
        message = ctx.message
        if message is None or ctx.chat_id is None:
            return False

        payload = _image_payload(message)
        if payload is None:
            return False
        url = _image_url(payload)

        service = self.app.tasks_service()
        if service is None:
            log.warning("vision_yandex: модуль tasks не загружен, разбирать текст некому")
            return False

        mid = message.mid
        if await service.find_duplicate(ctx.chat_id, mid):
            return True

        # Человек видит «печатает…», пока идёт распознавание.
        await ctx.typing()

        try:
            data = await ctx.client.download(url)
            mime = str(payload.get("mime_type") or payload.get("mimeType") or "") or None
            result = await self.ocr.recognize(data, mime=mime)
        except OcrError as exc:
            log.warning("vision_yandex: не удалось распознать %s: %s", mid, exc)
            await self._explain_failure(ctx, str(exc))
            return True
        except Exception:  # pragma: no cover - защита от неожиданных сбоев
            log.exception("vision_yandex: сбой при обработке картинки %s", mid)
            return True

        text = result.text.strip()
        if not text:
            log.info("vision_yandex: на картинке %s текста не найдено", mid)
            if not ctx.is_group:
                await ctx.reply("📷 На картинке не нашёл текста.")
            return True

        text = text[: self.settings.vision_max_chars]
        log.info("vision_yandex: распознано %d символов из %s", len(text), mid)

        candidate = await service.analyze(text, ctx.chat_id)
        if not candidate.is_task:
            # В личке показываем, что прочитали: иначе непонятно, работает ли бот.
            if not ctx.is_group:
                await ctx.reply("📷 Распознанный текст:\n\n" + text)
            return True

        is_admin = await ctx.is_admin()
        draft = await service.create_draft(
            chat_id=ctx.chat_id,
            author_id=ctx.user_id,
            candidate=candidate,
            is_admin=is_admin,
            message_mid=mid,
        )
        await ctx.reply(
            views.draft_text(draft, _author_name(ctx), is_admin),
            views.draft_keyboard(draft, is_admin),
        )
        return True

    async def _explain_failure(self, ctx: Any, reason: str) -> None:
        """Сообщает об ошибке только в личном диалоге, чтобы не шуметь в чате."""
        if ctx.is_group:
            return
        await ctx.reply(
            "📷 Не удалось прочитать изображение.\n"
            f"_Причина:_ {reason[:200]}\n\n"
            "Проверьте YC_API_KEY и YC_FOLDER_ID в .env."
        )

    async def teardown(self) -> None:
        await self.ocr.close()


MODULE = VisionModule
