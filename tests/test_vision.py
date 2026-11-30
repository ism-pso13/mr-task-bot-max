"""Тесты машинного зрения: клиент Yandex Vision OCR и плагин картинок."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from aiohttp import web

from app.vision import OcrError, YandexOcr, guess_mime

ROOT = Path(__file__).resolve().parent.parent

# Пиксель PNG — достаточно, чтобы проверить определение типа и отправку.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)
TASK_TEXT = "@Иван завтра в 16:00 пришли отчёт по продажам"


# ---------- клиент ----------


def test_guess_mime_by_signature():
    assert guess_mime(PNG) == "image/png"
    assert guess_mime(b"\xff\xd8\xff\xe0rest") == "image/jpeg"
    assert guess_mime(b"RIFF0000WEBPVP8 ") == "image/webp"
    assert guess_mime(b"%PDF-1.7") == "application/pdf"
    assert guess_mime(b"unknown-bytes") == "image/jpeg"
    assert guess_mime(b"unknown-bytes", fallback="image/png") == "image/png"


def test_parse_extracts_text_and_language():
    body = json.dumps(
        {
            "result": {
                "textAnnotation": {
                    "fullText": "привет",
                    "blocks": [{"languages": [{"languageCode": "ru"}]}],
                },
                "model": {"version": "page-v1"},
            }
        }
    )
    result = YandexOcr._parse(body)
    assert result.text == "привет"
    assert result.language == "ru"
    assert result.model == "page-v1"
    assert not result.is_empty


def test_parse_handles_empty_answer():
    result = YandexOcr._parse(json.dumps({"result": {}}))
    assert result.is_empty
    assert result.text == ""


def test_parse_rejects_garbage():
    with pytest.raises(OcrError):
        YandexOcr._parse("<html>502 Bad Gateway</html>")


async def test_recognize_without_keys_explains_itself(settings):
    settings.yandex_api_key = ""
    settings.yandex_folder_id = ""
    ocr = YandexOcr(settings)
    assert not ocr.is_configured
    with pytest.raises(OcrError, match="YC_API_KEY"):
        await ocr.recognize(PNG)


async def test_recognize_rejects_oversized_file(settings):
    settings.yandex_api_key = "test-key"
    settings.yandex_folder_id = "b1gtestfolder"
    settings.vision_max_bytes = 10
    ocr = YandexOcr(settings)
    with pytest.raises(OcrError, match="больше"):
        await ocr.recognize(PNG)


# ---------- плагин ----------


@pytest.fixture
async def vision_api():
    """Фейковый сервер: отдаёт картинку и отвечает как Vision OCR."""
    calls = {"ocr": 0, "payloads": [], "text": TASK_TEXT}

    async def image(_request):
        return web.Response(body=PNG, content_type="image/png")

    async def ocr(request):
        payload = await request.json()
        calls["ocr"] += 1
        calls["payloads"].append(
            {
                "payload": payload,
                "authorization": request.headers.get("Authorization"),
                "folder": request.headers.get("x-folder-id"),
            }
        )
        return web.json_response(
            {"result": {"textAnnotation": {"fullText": calls["text"], "blocks": []}}}
        )

    application = web.Application()
    application.router.add_get("/image", image)
    application.router.add_post("/ocr", ocr)
    runner = web.AppRunner(application)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    try:
        yield f"http://127.0.0.1:{port}", calls
    finally:
        await runner.cleanup()


def _image_update(base: str, chat_type: str = "chat", mid: str = "mid-img-1") -> dict:
    from mock_max_server import make_message_update

    update = make_message_update("", chat_id=100, user_id=1, chat_type=chat_type, mid=mid)
    update["message"]["body"]["attachments"] = [
        {"type": "image", "payload": {"url": f"{base}/image", "token": "file-token"}}
    ]
    return update


async def test_plugin_turns_screenshot_into_draft(settings, server, vision_api):
    """Скриншот с поручением превращается в черновик задачи."""
    from app.core.app import BotApp
    from app.platforms.max.client import MaxClient
    from app.platforms.max.types import parse_update

    base, calls = vision_api
    settings.yandex_api_key = "test-key"
    settings.yandex_folder_id = "b1gtestfolder"
    settings.vision_ocr_endpoint = f"{base}/ocr"
    settings.plugins_dir = ROOT / "plugins"

    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        assert "vision_yandex" in application.loader.loaded

        await application.handle_update(parse_update(_image_update(base)))

        assert calls["ocr"] == 1, "картинка должна уйти в OCR ровно один раз"
        sent = calls["payloads"][0]
        assert sent["authorization"] == "Api-Key test-key"
        assert sent["folder"] == "b1gtestfolder"
        assert sent["payload"]["languageCodes"] == ["ru", "en"]
        assert sent["payload"]["content"], "изображение передаётся в base64"

        replies = [m["text"] or "" for m in server.sent_messages]
        assert any("Похоже на задачу" in text for text in replies), replies
        assert any("отчёт по продажам" in text for text in replies), replies

        # «Печатает…» показывается, пока идёт распознавание
        assert server.actions, "бот должен показывать статус набора"
    finally:
        await application.shutdown()


async def test_plugin_stays_silent_for_non_task_image(settings, server, vision_api):
    """Картинка без поручения не создаёт черновик и не шумит в чате."""
    from app.core.app import BotApp
    from app.platforms.max.client import MaxClient
    from app.platforms.max.types import parse_update

    base, calls = vision_api
    calls["text"] = "доброе утро, спасибо за вчерашнюю встречу"
    settings.yandex_api_key = "test-key"
    settings.yandex_folder_id = "b1gtestfolder"
    settings.vision_ocr_endpoint = f"{base}/ocr"
    settings.plugins_dir = ROOT / "plugins"

    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        await application.handle_update(parse_update(_image_update(base, mid="mid-img-2")))
        assert calls["ocr"] == 1
        replies = [m["text"] or "" for m in server.sent_messages]
        assert not any("Похоже на задачу" in text for text in replies), replies
    finally:
        await application.shutdown()


async def test_plugin_is_inert_without_keys(settings, server, vision_api):
    """Без ключей Яндекса картинки просто не обрабатываются."""
    from app.core.app import BotApp
    from app.platforms.max.client import MaxClient
    from app.platforms.max.types import parse_update

    base, calls = vision_api
    settings.yandex_api_key = ""
    settings.yandex_folder_id = ""
    settings.vision_ocr_endpoint = f"{base}/ocr"
    settings.plugins_dir = ROOT / "plugins"

    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        await application.handle_update(parse_update(_image_update(base, mid="mid-img-3")))
        assert calls["ocr"] == 0
        assert not server.sent_messages
    finally:
        await application.shutdown()
