"""Чистка текста задачи: убрать упоминание, срок и служебные слова."""

from __future__ import annotations

import re

_CONNECTORS = re.compile(r"^(?:,|:|;|\-|—|–|\.)\s*")
_LEADING_PREPOSITIONS = re.compile(
    r"^(?:до|к|ко|в|во|на|по|с|со|что|чтобы|нужно|надо|необходимо|пожалуйста|плз)\b[\s,]*",
    re.IGNORECASE,
)
_MULTISPACE = re.compile(r"\s{2,}")


def _strip_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """Удаляет фрагменты по границам, не сдвигая остальной текст."""
    if not spans:
        return text
    result = []
    cursor = 0
    for start, end in sorted(spans):
        if start < cursor:
            continue
        result.append(text[cursor:start])
        cursor = end
    result.append(text[cursor:])
    return "".join(result)


def clean_title(text: str, spans: list[tuple[int, int]] | None = None) -> str:
    """Возвращает читаемый заголовок задачи."""
    result = _strip_spans(text or "", spans or [])
    result = _MULTISPACE.sub(" ", result).strip()
    result = _CONNECTORS.sub("", result)
    # Убираем повторяющиеся знаки препинания и висячие запятые в начале
    result = re.sub(r"^[\s,.;:!\-—–]+", "", result)
    result = re.sub(r"\s+([,.;:!?])", r"\1", result)
    result = result.strip(" ,;:-—–")
    if not result:
        return ""
    return result[0].upper() + result[1:] if result[0].islower() else result


def safe_filename(name: str, fallback: str = "protocol") -> str:
    """Безопасное имя файла (кириллица сохраняется)."""
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", name).strip(" ._")
    cleaned = _MULTISPACE.sub(" ", cleaned)
    return cleaned[:80] or fallback


def shorten(text: str, limit: int = 80) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
