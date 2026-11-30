"""Тесты доменной логики: сроки, детект задач, чистка текста."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.domain import clean_title, extract_candidate, parse_due
from app.domain.detection import extract_mention

MSK = ZoneInfo("Europe/Moscow")
# четверг, 26 ноября 2026, 10:00
NOW = datetime(2026, 11, 26, 10, 0, tzinfo=MSK)


def due_dt(text: str) -> datetime | None:
    result = parse_due(text, "Europe/Moscow", NOW)
    return datetime.fromtimestamp(result.ts, MSK) if result.ts else None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("завтра в 16:00", "2026-11-27 16:00"),
        ("сегодня к 18:30", "2026-11-26 18:30"),
        ("послезавтра", "2026-11-28 18:00"),
        ("через 2 дня", "2026-11-28 18:00"),
        ("через 3 часа", "2026-11-26 13:00"),
        ("до пятницы", "2026-11-27 18:00"),
        ("в пятницу в 10:00", "2026-11-27 10:00"),
        ("25.12", "2026-12-25 18:00"),
        ("25 декабря 2026", "2026-12-25 18:00"),
        ("до конца недели", "2026-11-29 23:59"),
    ],
)
def test_parse_due(text: str, expected: str) -> None:
    moment = due_dt(text)
    assert moment is not None, f"срок не найден в {text!r}"
    assert moment.strftime("%Y-%m-%d %H:%M") == expected


def test_parse_due_not_found() -> None:
    assert due_dt("просто сообщение без срока") is None


def test_only_time_in_future_rolls_to_tomorrow() -> None:
    # сейчас 10:00, «в 9 утра» уже прошло → завтра
    moment = due_dt("в 9 утра")
    assert moment is not None
    assert moment.strftime("%Y-%m-%d %H:%M") == "2026-11-27 09:00"


def test_past_explicit_date_not_shifted() -> None:
    moment = due_dt("25.11")
    assert moment is not None
    assert moment.strftime("%Y-%m-%d") == "2026-11-25"


def test_weekday_case_forms() -> None:
    for text in ("до пятницы", "к пятнице", "в пятницу", "пятница"):
        assert due_dt(text) is not None, text


def test_extract_mention() -> None:
    alias, span = extract_mention("@Иван завтра отчёт")
    assert alias == "Иван"
    assert span is not None and span[0] == 0


def test_candidate_is_task_with_mention_and_due() -> None:
    candidate = extract_candidate("@Иван завтра в 16:00 пришли отчёт", "Europe/Moscow")
    assert candidate.is_task
    assert candidate.assignee_raw == "Иван"
    assert candidate.due.found
    assert "@" not in candidate.title
    assert "завтра" not in candidate.title.lower()
    assert candidate.title.startswith("Пришли")


def test_question_is_not_task() -> None:
    candidate = extract_candidate("@Иван ты сделал отчёт?", "Europe/Moscow")
    assert not candidate.is_task


def test_chatter_is_not_task() -> None:
    candidate = extract_candidate("доброе утро, коллеги", "Europe/Moscow")
    assert not candidate.is_task


def test_infinitive_without_verb_list_is_task() -> None:
    candidate = extract_candidate("в пятницу в 10:00 сдать отчёт", "Europe/Moscow")
    assert candidate.is_task


def test_clean_title_removes_mentions_and_deadline() -> None:
    title = clean_title("@ivan завтра в 10:00 подготовить смету", spans=[(0, 5), (6, 20)])
    assert "ivan" not in title.lower()
    assert "смету" in title.lower()


def test_strict_mentions_flag() -> None:
    candidate = extract_candidate("завтра подготовить смету", "Europe/Moscow", require_mention=True)
    assert not candidate.is_task
