"""Экспорт и импорт протокола задач: XLSX и PDF.

Зависимости необязательные для остального бота: если openpyxl/reportlab
не установлены, модуль просто сообщит об этом, а бот продолжит работать.
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.db import STATUS_CANCELED, STATUS_DONE, STATUS_OPEN, Task

log = logging.getLogger(__name__)

STATUS_LABELS = {
    STATUS_OPEN: "Открыта",
    STATUS_DONE: "Закрыта",
    STATUS_CANCELED: "Отменена",
}

HEADERS = ["№", "Задача", "Исполнитель", "Срок", "Статус", "Автор", "Создана", "Закрыта"]


def _fmt(ts: int | None, tz: str) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%d.%m.%Y %H:%M")


def _rows(tasks: list[Task], names: dict[int, str], tz: str) -> list[list[str]]:
    rows = []
    for task in tasks:
        rows.append(
            [
                str(task.id),
                task.title,
                names.get(task.assignee_id or 0, task.assignee_raw or ""),
                _fmt(task.due_ts, tz),
                STATUS_LABELS.get(task.status, task.status),
                names.get(task.author_id, str(task.author_id)),
                _fmt(task.created_at, tz),
                _fmt(task.done_at, tz),
            ]
        )
    return rows


def build_xlsx(tasks: list[Task], names: dict[int, str], tz: str, title: str = "Протокол задач") -> bytes:
    """Собирает XLSX в память."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Задачи"

    sheet.append(HEADERS)
    header_fill = PatternFill("solid", fgColor="DDEBF7")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in _rows(tasks, names, tz):
        sheet.append(row)

    widths = [6, 60, 22, 18, 12, 22, 18, 18]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    # Лист со сводкой
    summary = workbook.create_sheet("Сводка")
    summary.append(["Показатель", "Значение"])
    summary.append(["Всего задач", len(tasks)])
    for status, label in STATUS_LABELS.items():
        summary.append([f"Статус: {label}", len([t for t in tasks if t.status == status])])
    summary.append(["Сформирован", datetime.now(ZoneInfo(tz)).strftime("%d.%m.%Y %H:%M")])
    summary.column_dimensions["A"].width = 28
    summary.column_dimensions["B"].width = 22

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _register_font() -> str:
    """Ищет шрифт с кириллицей; иначе остаётся Helvetica (латиница)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    candidates = [
        Path(__file__).resolve().parent.parent.parent.parent / "assets" / "fonts" / "DejaVuSans.ttf",
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for path in candidates:
        try:
            if path.exists():
                pdfmetrics.registerFont(TTFont("CyrFont", str(path)))
                return "CyrFont"
        except Exception as exc:  # pragma: no cover
            log.warning("Не удалось подключить шрифт %s: %s", path, exc)
    log.warning("Шрифт с кириллицей не найден: PDF может отображать текст некорректно")
    return "Helvetica"


def build_pdf(tasks: list[Task], names: dict[int, str], tz: str, title: str = "Протокол задач") -> bytes:
    """Собирает PDF в память."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font = _register_font()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleRu", parent=styles["Title"], fontName=font, fontSize=16)
    cell_style = ParagraphStyle("CellRu", fontName=font, fontSize=7.5, leading=9)
    head_style = ParagraphStyle("HeadRu", fontName=font, fontSize=8, leading=10, textColor=colors.white)

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=title,
    )

    generated = datetime.now(ZoneInfo(tz)).strftime("%d.%m.%Y %H:%M")
    story = [Paragraph(title, title_style), Spacer(1, 4 * mm)]
    story.append(Paragraph(f"Сформирован: {generated}. Задач: {len(tasks)}", cell_style))
    story.append(Spacer(1, 3 * mm))

    data = [[Paragraph(h, head_style) for h in HEADERS]]
    for row in _rows(tasks, names, tz):
        data.append([Paragraph(str(value), cell_style) for value in row])

    if len(data) == 1:
        story.append(Paragraph("Задач нет.", cell_style))
    else:
        table = Table(
            data,
            repeatRows=1,
            colWidths=[12 * mm, 95 * mm, 34 * mm, 28 * mm, 20 * mm, 32 * mm, 28 * mm, 28 * mm],
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2F5597")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#B4C6E7")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F6FC")]),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(table)

    document.build(story)
    return buffer.getvalue()


def parse_xlsx(data: bytes, tz: str) -> list[dict]:
    """Читает XLSX и возвращает строки задач.

    Ожидаемые колонки (регистр не важен): задача/title, исполнитель/assignee,
    срок/due, статус/status. Лишние колонки игнорируются.
    """
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []

    header = [str(cell or "").strip().lower() for cell in rows[0]]

    def find(*names: str) -> int | None:
        for index, value in enumerate(header):
            if value in names:
                return index
        return None

    idx_title = find("задача", "title", "описание", "task")
    idx_assignee = find("исполнитель", "assignee", "ответственный")
    idx_due = find("срок", "due", "дедлайн", "deadline")
    idx_status = find("статус", "status")
    if idx_title is None:
        raise ValueError("В файле нет колонки «Задача»")

    result: list[dict] = []
    for raw in rows[1:]:
        if raw is None:
            continue
        title = raw[idx_title] if idx_title < len(raw) else None
        if not title:
            continue
        result.append(
            {
                "title": str(title).strip()[:300],
                "assignee": str(raw[idx_assignee]).strip() if idx_assignee is not None and idx_assignee < len(raw) and raw[idx_assignee] else None,
                "due": str(raw[idx_due]).strip() if idx_due is not None and idx_due < len(raw) and raw[idx_due] else None,
                "status": str(raw[idx_status]).strip().lower() if idx_status is not None and idx_status < len(raw) and raw[idx_status] else "",
            }
        )
    return result
