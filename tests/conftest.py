"""Общие фикстуры тестов: временная БД, фейковый MAX и готовое приложение."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from app.config import load_settings  # noqa: E402
from app.core.app import BotApp  # noqa: E402
from app.platforms.max.client import MaxClient  # noqa: E402
from mock_max_server import MockMaxServer  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    """Настройки, изолированные от реального .env."""
    s = load_settings()
    s.db_path = tmp_path / "test.db"
    s.out_dir = tmp_path / "out"
    s.plugins_dir = tmp_path / "plugins"
    s.token = ""
    s.llm_provider = "none"
    s.modules_enabled = ()
    s.modules_disabled = ()
    s.admin_ids = ()
    s.strict_mentions = False
    s.quiet_from = 0
    s.quiet_to = 0
    s.due_check_interval = 60
    s.ensure_dirs()
    return s


@pytest.fixture
async def server():
    """Локальный сервер, изображающий MAX Bot API."""
    srv = MockMaxServer()
    srv.base_url = await srv.start()
    try:
        yield srv
    finally:
        await srv.stop()


@pytest.fixture
async def app(settings, server):
    """Приложение с подключёнными модулями и фейковым клиентом MAX."""
    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        yield application
    finally:
        await application.shutdown()
