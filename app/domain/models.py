"""Доменные модели: кандидат в задачу и результат разбора."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.domain.repeat import RepeatRule


@dataclass(slots=True)
class DueResult:
    """Результат разбора срока."""

    ts: int | None = None            # Unix epoch (UTC), секунды
    text: str | None = None          # как срок был написан в сообщении
    span: tuple[int, int] | None = None  # границы найденного фрагмента в тексте
    has_time: bool = False           # был ли указан час, а не только дата

    @property
    def found(self) -> bool:
        return self.ts is not None


@dataclass(slots=True)
class Candidate:
    """Черновик задачи, извлечённый из сообщения."""

    title: str
    assignee_raw: str | None = None
    assignee_span: tuple[int, int] | None = None
    due: DueResult = field(default_factory=DueResult)
    confidence: float = 0.0
    source: str = "heuristic"        # heuristic | llm
    reasons: list[str] = field(default_factory=list)
    repeat: RepeatRule | None = None

    @property
    def is_task(self) -> bool:
        return self.confidence >= 0.5 and bool(self.title)
