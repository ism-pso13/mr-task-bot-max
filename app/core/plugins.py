"""Система модулей (плагинов).

Модуль — это класс с манифестом, который регистрирует свои обработчики,
кнопки и фоновые задачи. Ядро о модулях ничего не знает: всё находится
в app/modules (встроенные) и plugins/ (внешние, подключаются без правки ядра).

Чтобы добавить функцию бота:
  1. скопируйте app/modules/example → plugins/my_feature
  2. переименуйте манифест и класс
  3. перезапустите бота
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.router import Router
from app.core.scheduler import Job

if TYPE_CHECKING:  # pragma: no cover
    from app.core.app import BotApp

log = logging.getLogger(__name__)


@dataclass(slots=True)
class Manifest:
    """Паспорт модуля."""

    name: str
    title: str = ""
    version: str = "1.0.0"
    description: str = ""
    default_enabled: bool = True
    requires: tuple[str, ...] = ()
    commands: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.name.isidentifier():
            raise ValueError(f"Имя модуля должно быть идентификатором Python: {self.name!r}")
        self.title = self.title or self.name
        self.commands = tuple(self.commands)


class Module:
    """Базовый класс модуля."""

    manifest: Manifest

    def __init__(self, app: "BotApp") -> None:
        self.app = app
        self.router: Router = app.router.child(self.manifest.name)

    # --- переопределяемые хуки ---

    async def setup(self) -> None:
        """Регистрация обработчиков, задач и кнопок."""

    async def teardown(self) -> None:
        """Освобождение ресурсов при остановке."""

    def jobs(self) -> list[Job]:
        """Фоновые задачи модуля."""
        return []

    def commands(self) -> list[dict[str, str]]:
        """Команды для меню бота в MAX."""
        return [{"name": name.lstrip("/"), "description": desc} for name, desc in self.manifest.commands]

    # --- удобства для наследников ---

    @property
    def settings(self) -> Any:
        return self.app.settings

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Module {self.manifest.name} v{self.manifest.version}>"


class ModuleLoader:
    """Находит, загружает и выгружает модули."""

    def __init__(self, app: "BotApp") -> None:
        self.app = app
        self.loaded: dict[str, Module] = {}
        self.failed: dict[str, str] = {}

    # --- поиск ---

    def discover(self) -> list[tuple[str, type[Module], str]]:
        """Возвращает (имя, класс, источник) для всех найденных модулей."""
        found: list[tuple[str, type[Module], str]] = []

        builtin_dir = Path(__file__).resolve().parent.parent / "modules"
        for path in sorted(builtin_dir.iterdir()) if builtin_dir.exists() else []:
            if not path.is_dir() or path.name.startswith("_"):
                continue
            if not (path / "module.py").exists():
                continue
            module_class = self._import_builtin(path.name)
            if module_class is not None:
                found.append((path.name, module_class, "builtin"))

        plugins_dir = self.app.settings.plugins_dir
        if plugins_dir.exists():
            for path in sorted(plugins_dir.iterdir()):
                if not path.is_dir() or path.name.startswith(("_", ".")):
                    continue
                if not (path / "module.py").exists():
                    continue
                module_class = self._import_plugin(path)
                if module_class is not None:
                    found.append((path.name, module_class, "plugin"))

        return found

    @staticmethod
    def _import_builtin(name: str) -> type[Module] | None:
        try:
            module = importlib.import_module(f"app.modules.{name}.module")
        except Exception:
            log.exception("Не удалось импортировать встроенный модуль %s", name)
            return None
        return getattr(module, "MODULE", None)

    @staticmethod
    def _import_plugin(path: Path) -> type[Module] | None:
        name = path.name
        package_init = path / "__init__.py"
        try:
            if str(path.parent) not in sys.path:
                sys.path.insert(0, str(path.parent))
            if package_init.exists():
                module = importlib.import_module(f"{name}.module")
            else:
                spec = importlib.util.spec_from_file_location(f"plugin_{name}", path / "module.py")
                if spec is None or spec.loader is None:
                    raise ImportError("не удалось создать spec")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
        except Exception:
            log.exception("Не удалось импортировать плагин %s", name)
            return None
        return getattr(module, "MODULE", None)

    # --- включение ---

    def is_enabled(self, manifest: Manifest) -> bool:
        settings = self.app.settings
        if manifest.name in settings.modules_disabled:
            return False
        if settings.modules_enabled:
            return manifest.name in settings.modules_enabled
        return manifest.default_enabled

    async def load_all(self) -> None:
        discovered = self.discover()
        if not discovered:
            log.warning("Модули не найдены")
            return

        pending = list(discovered)
        # Несколько проходов, чтобы зависимости (requires) загрузились первыми
        for _ in range(3):
            progress = False
            for name, module_class, source in list(pending):
                manifest = getattr(module_class, "manifest", None)
                if manifest is None:
                    log.error("Модуль %s без манифеста — пропущен", name)
                    pending.remove((name, module_class, source))
                    continue
                if not self.is_enabled(manifest):
                    log.info("Модуль %s отключён настройками", name)
                    pending.remove((name, module_class, source))
                    progress = True
                    continue
                missing = [dep for dep in manifest.requires if dep not in self.loaded]
                if missing:
                    continue
                await self._load_one(module_class, source)
                pending.remove((name, module_class, source))
                progress = True
            if not progress:
                break

        for name, _cls, _source in pending:
            log.error("Модуль %s не загружен: не выполнены зависимости", name)
            self.failed[name] = "не выполнены зависимости"

    async def _load_one(self, module_class: type[Module], source: str) -> None:
        name = module_class.manifest.name
        try:
            instance = module_class(self.app)
            await instance.setup()
        except Exception as exc:
            log.exception("Ошибка инициализации модуля %s", name)
            self.failed[name] = str(exc)
            return
        self.loaded[name] = instance
        for job in instance.jobs():
            job.module = job.module or name
            self.app.scheduler.add(job)
        log.info("Модуль загружен: %s v%s (%s)", name, module_class.manifest.version, source)

    async def unload_all(self) -> None:
        for name, module in list(self.loaded.items()):
            try:
                await module.teardown()
            except Exception:
                log.exception("Ошибка выгрузки модуля %s", name)
        self.loaded.clear()

    def commands(self) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        for module in self.loaded.values():
            result.extend(module.commands())
        return result[:32]

    def status(self) -> dict[str, Any]:
        return {
            "loaded": {name: m.manifest.version for name, m in self.loaded.items()},
            "failed": dict(self.failed),
        }
