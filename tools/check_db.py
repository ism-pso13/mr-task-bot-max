"""Диагностика: открывается ли БД и работают ли запросы (вне pytest)."""

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Database, TaskRepo, now_ts


async def main() -> None:
    path = Path(tempfile.mkdtemp()) / "diag.db"
    print("connect...", flush=True)
    db = Database(path)
    await db.connect()
    print("connected, schema:", await db.get_meta("schema_version"), flush=True)
    repo = TaskRepo(db)
    task_id = await repo.create(chat_id=1, author_id=1, title="тест", due_ts=now_ts() + 60)
    print("created:", task_id, flush=True)
    print("list:", [t.title for t in await repo.list_tasks(1)], flush=True)
    await db.close()
    print("closed", flush=True)


asyncio.run(asyncio.wait_for(main(), timeout=15))
print("done")
