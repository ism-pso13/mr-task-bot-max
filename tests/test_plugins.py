"""Тесты системы модулей: обнаружение, включение/отключение, изоляция."""

from __future__ import annotations

from app.core.plugins import Manifest, ModuleLoader


async def test_discovers_builtin_modules(app):
    names = set(app.loader.loaded)
    assert {"tasks", "menu", "report", "users", "protocol", "example"} <= names


async def test_commands_are_collected(app):
    commands = {c["name"] for c in app.loader.commands()}
    assert {"tasks", "all", "help", "stats", "protocol", "ping"} <= commands


async def test_disabled_module_not_loaded(settings, server):
    from app.core.app import BotApp
    from app.platforms.max.client import MaxClient

    settings.modules_disabled = ("example", "protocol")
    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        assert "example" not in application.loader.loaded
        assert "protocol" not in application.loader.loaded
        assert "tasks" in application.loader.loaded
    finally:
        await application.shutdown()


async def test_enabled_whitelist(settings, server):
    from app.core.app import BotApp
    from app.platforms.max.client import MaxClient

    settings.modules_enabled = ("tasks",)
    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        assert set(application.loader.loaded) == {"tasks"}
    finally:
        await application.shutdown()


async def test_manifest_validates_name():
    try:
        Manifest(name="плохое имя")
    except ValueError:
        return
    raise AssertionError("манифест должен отвергать не-идентификаторы")


async def test_external_plugin_is_picked_up(settings, server, tmp_path):
    """Плагин из plugins/ подключается без правки ядра."""
    plugin_dir = settings.plugins_dir / "hello_world"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "__init__.py").write_text("", encoding="utf-8")
    (plugin_dir / "module.py").write_text(
        '''
from app.core.filters import Command
from app.core.plugins import Manifest, Module

MANIFEST = Manifest(name="hello_world", title="Привет", commands=(("/hello", "Привет"),))


class HelloModule(Module):
    manifest = MANIFEST

    async def setup(self):
        @self.router.message(Command("hello"), priority=10)
        async def hello(ctx):
            await ctx.reply("привет из плагина")


MODULE = HelloModule
''',
        encoding="utf-8",
    )

    from app.core.app import BotApp
    from app.platforms.max.client import MaxClient
    from app.platforms.max.types import parse_update
    from mock_max_server import make_message_update

    client = MaxClient(token="test-token", base_url=server.base_url, timeout=5)
    application = BotApp(settings, client=client)
    await application.startup()
    try:
        assert "hello_world" in application.loader.loaded
        await application.handle_update(parse_update(make_message_update("/hello", chat_id=100, user_id=1)))
        assert any("привет из плагина" in (m["text"] or "") for m in server.sent_messages)
    finally:
        await application.shutdown()
