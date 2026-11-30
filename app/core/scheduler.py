"""Планировщик фоновых задач модулей.

Поддерживает два вида расписания:
  * every=N секунд — периодический опрос (напоминания о сроках);
  * daily_at="09:00" — ежедневная сводка в заданное время (в часовом поясе бота).

Внешних зависимостей нет: asyncio + zoneinfo.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

JobFunc = Callable[[], Awaitable[None]]


@dataclass(slots=True)
class Job:
    """Фоновая задача модуля."""

    name: str
    func: JobFunc
    every: int | None = None
    daily_at: str | None = None
    run_on_start: bool = False
    module: str = ""

    def __post_init__(self) -> None:
        if self.every is None and self.daily_at is None:
            raise ValueError(f"Задача {self.name}: нужен every или daily_at")
        if self.every is not None and self.every < 5:
            raise ValueError(f"Задача {self.name}: интервал меньше 5 секунд не поддерживается")


class Scheduler:
    """Запускает и останавливает фоновые задачи."""

    def __init__(self, tz_name: str = "Europe/Moscow") -> None:
        self.tz_name = tz_name
        self._jobs: list[Job] = []
        self._tasks: list[asyncio.Task] = []
        self._running = False

    def add(self, job: Job) -> None:
        self._jobs.append(job)
        log.debug("Добавлена фоновая задача %s (%s)", job.name, job.module)

    @property
    def jobs(self) -> list[Job]:
        return list(self._jobs)

    async def _run_periodic(self, job: Job) -> None:
        assert job.every is not None
        if job.run_on_start:
            await self._safe_call(job)
        while self._running:
            try:
                await asyncio.sleep(job.every)
            except asyncio.CancelledError:
                raise
            if not self._running:
                break
            await self._safe_call(job)

    async def _run_daily(self, job: Job) -> None:
        tz = ZoneInfo(self.tz_name)
        hour, minute = self._parse_daily(job.daily_at or "09:00")
        while self._running:
            now = datetime.now(tz)
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            delay = (target - now).total_seconds()
            log.debug("Задача %s: следующий запуск через %.0f c", job.name, delay)
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise
            if not self._running:
                break
            await self._safe_call(job)

    @staticmethod
    def _parse_daily(value: str) -> tuple[int, int]:
        try:
            hour_str, minute_str = value.strip().split(":", 1)
            hour, minute = int(hour_str), int(minute_str)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return hour, minute
        except (ValueError, AttributeError):
            pass
        log.warning("Некорректное время REMIND_AT=%r, использую 09:00", value)
        return 9, 0

    async def _safe_call(self, job: Job) -> None:
        try:
            await job.func()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Фоновая задача %s завершилась ошибкой", job.name)

    def start(self) -> None:
        self._running = True
        for job in self._jobs:
            coro = self._run_daily(job) if job.daily_at else self._run_periodic(job)
            task = asyncio.create_task(coro, name=f"job:{job.name}")
            self._tasks.append(task)
        log.info("Планировщик запущен: %d задач", len(self._tasks))

    async def stop(self) -> None:
        self._running = False
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()
        log.info("Планировщик остановлен")
