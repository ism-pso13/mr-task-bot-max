"""Диагностика обнаружения модулей."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import load_settings
from app.core.app import BotApp
from app.core.plugins import ModuleLoader

settings = load_settings()
app = BotApp(settings)
loader = ModuleLoader(app)

builtin_dir = Path(__file__).resolve().parent.parent / "app" / "modules"
print("builtin_dir:", builtin_dir, "exists:", builtin_dir.exists())
for path in sorted(builtin_dir.iterdir()):
    print(" ", path.name, "dir:", path.is_dir(), "module.py:", (path / "module.py").exists())

print("\ndiscover():")
found = loader.discover()
for name, cls, source in found:
    print("  ", name, cls, source)
print("total:", len(found))
print("failed:", loader.failed)
