"""Машинное зрение: распознавание изображений (не генерация).

Модуль отвечает только за «прочитать картинку»: принимает байты изображения
и возвращает текст. Что делать с текстом, решает вызывающий код.

Провайдер — Yandex Vision OCR: работает из России без VPN, оплата
российской картой, ключ тот же, что у Yandex AI Studio.
"""

from __future__ import annotations

from app.vision.yandex_ocr import OcrError, OcrResult, YandexOcr, guess_mime

__all__ = ["OcrError", "OcrResult", "YandexOcr", "guess_mime"]
