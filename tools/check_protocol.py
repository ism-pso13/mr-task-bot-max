"""Проверка сборки протокола: XLSX и PDF, включая кириллицу."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import Task  # noqa: E402
from app.modules.protocol import export  # noqa: E402

now = 1_764_000_000
tasks = [
    Task(id=1, chat_id=1, author_id=1, assignee_id=2, assignee_raw="Иван",
         title="Подготовить отчёт по продажам за ноябрь", due_ts=now, due_text="завтра",
         status="OPEN", draft_id=1, created_at=now - 3600, done_at=None),
    Task(id=2, chat_id=1, author_id=1, assignee_id=None, assignee_raw="Анна",
         title="Согласовать смету и договор с подрядчиком", due_ts=now + 86400, due_text="до пятницы",
         status="DONE", draft_id=2, created_at=now - 7200, done_at=now - 60),
]
names = {1: "Иван Петров", 2: "Анна Сидорова"}

xlsx = export.build_xlsx(tasks, names, "Europe/Moscow")
pdf = export.build_pdf(tasks, names, "Europe/Moscow")
print("XLSX байт:", len(xlsx), "| начало:", xlsx[:2])
print("PDF  байт:", len(pdf), "| начало:", pdf[:4])

out = ROOT / "var" / "out"
out.mkdir(parents=True, exist_ok=True)
(out / "sample.xlsx").write_bytes(xlsx)
(out / "sample.pdf").write_bytes(pdf)

# Проверяем обратное чтение XLSX
rows = export.parse_xlsx(xlsx, "Europe/Moscow")
print("Импорт строк:", len(rows))
for row in rows:
    print("  ", row["title"][:40], "|", row["assignee"], "|", row["due"], "|", row["status"])
print("Файлы:", (out / "sample.xlsx"), (out / "sample.pdf"))
