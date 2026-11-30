"""Определение «похоже ли сообщение на задачу» и извлечение полей.

Работает без LLM (эвристики). Если подключён LLM-провайдер, модуль задач
может уточнить результат — но базовый сценарий работает и без него.
"""

from __future__ import annotations

import re

from app.domain.due import parse_due
from app.domain.models import Candidate, DueResult
from app.domain.repeat import parse_repeat
from app.domain.text import clean_title

# Глаголы-действия, характерные для постановки задачи
ACTION_VERBS = {
    "сделать", "сделай", "подготовить", "подготовь", "прислать", "пришли", "отправить",
    "отправь", "проверить", "проверь", "согласовать", "согласуй", "написать", "напиши",
    "позвонить", "позвони", "заказать", "закажи", "оплатить", "оплати", "заполнить",
    "заполни", "обновить", "обнови", "исправить", "исправь", "уточнить", "уточни",
    "собрать", "собери", "выслать", "вышли", "перезвонить", "перезвони", "оформить",
    "оформи", "сверить", "сверь", "разобраться", "разберись", "посмотреть", "посмотри",
    "сформировать", "сформируй", "утвердить", "утверди", "загрузить", "загрузи",
    "выгрузить", "выгрузи", "передать", "передай", "закончить", "закончи", "доделать",
    "доделай", "договориться", "договорись", "связаться", "свяжись", "подписать",
    "подпиши", "рассчитать", "рассчитай", "протестировать", "протестируй",
}

_MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-zА-Яа-яЁё0-9_.\-]{2,64})")
# «@Иван» в MAX — не настоящий username, поэтому дополнительно ловим имя после @
# с кириллицей, а также обращение вида «Иван, ...» в начале строки.
_NAME_ADDRESS_RE = re.compile(r"^([А-ЯЁ][а-яё]{2,20})\s*,", re.UNICODE)

_QUESTION_RE = re.compile(r"\?\s*$")

# Инфинитив глагола: «сдать», «проверить», «отправить».
# Требуем гласную перед «ть», иначе под правило попадут «часть», «новость».
_INFINITIVE_RE = re.compile(r"\b[а-яё]{2,}(?:а|я|и|е|у|ы)ть\b", re.IGNORECASE)
_NOUN_FALSE_POSITIVES = {"сеть", "путь", "мать", "деть", "плеть", "теть"}


def extract_mention(text: str) -> tuple[str | None, tuple[int, int] | None]:
    """Возвращает алиас исполнителя и границы @упоминания."""
    match = _MENTION_RE.search(text)
    if match:
        return match.group(1), match.span()
    return None, None


def looks_like_task(text: str, has_mention: bool, due: DueResult) -> tuple[bool, float, list[str]]:
    """Эвристическая оценка: сообщение похоже на постановку задачи."""
    reasons: list[str] = []
    score = 0.0
    lowered = text.lower()

    if has_mention:
        score += 0.45
        reasons.append("есть @упоминание исполнителя")

    if due.found:
        score += 0.30
        reasons.append("найден срок")

    verbs = {w for w in re.findall(r"[а-яё]+", lowered) if w in ACTION_VERBS}
    if verbs:
        score += 0.25
        reasons.append(f"глагол действия: {', '.join(sorted(verbs)[:3])}")
    else:
        infinitives = {
            word
            for word in _INFINITIVE_RE.findall(lowered)
            if word not in _NOUN_FALSE_POSITIVES
        }
        if infinitives:
            score += 0.15
            reasons.append(f"инфинитив действия: {', '.join(sorted(infinitives)[:3])}")

    words = [w for w in re.findall(r"[а-яёa-z0-9]+", lowered)]
    if len(words) >= 3:
        score += 0.10
        reasons.append("содержательный текст")

    if _QUESTION_RE.search(text):
        score -= 0.35
        reasons.append("это вопрос")

    if len(words) <= 1:
        score -= 0.30
        reasons.append("слишком коротко")

    return score >= 0.5, round(min(score, 1.0), 2), reasons


def extract_candidate(
    text: str,
    tz_name: str = "Europe/Moscow",
    require_mention: bool = False,
) -> Candidate:
    """Извлекает черновик задачи из текста сообщения (без LLM)."""
    raw = (text or "").strip()
    if not raw:
        return Candidate(title="", confidence=0.0, reasons=["пустое сообщение"])

    alias, mention_span = extract_mention(raw)
    if alias is None:
        address = _NAME_ADDRESS_RE.search(raw)
        if address:
            alias = address.group(1)
            mention_span = address.span(1)

    due = parse_due(raw, tz_name)
    repeat = parse_repeat(raw)
    is_task, confidence, reasons = looks_like_task(raw, alias is not None, due)

    if repeat is not None:
        # «каждый день», «по пятницам» — это уже повод считать сообщение задачей
        confidence = min(confidence + 0.2, 1.0)
        is_task = is_task or confidence >= 0.5
        reasons.append(f"повтор: {repeat.describe()}")

    if require_mention and alias is None:
        is_task = False
        confidence = 0.0
        reasons.append("нужно @упоминание (STRICT_MENTIONS=1)")

    title = clean_title(raw, spans=[s for s in (mention_span, due.span, repeat.span if repeat else None) if s])

    return Candidate(
        title=title,
        assignee_raw=alias,
        assignee_span=mention_span,
        due=due,
        confidence=confidence if is_task else min(confidence, 0.49),
        source="heuristic",
        reasons=reasons,
        repeat=repeat,
    )
