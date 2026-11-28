from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


WORKBOOK_COLUMNS = (
    "层级",
    "要素名称",
    "评分细则",
    "扣分项",
    "可改默认分",
    "默认分",
    "要素分类",
    "分数类型",
    "最高分",
    "最低分",
    "级差",
    "分数序列",
    "AI分数类型",
)


def write_template_workbook(
    rows: Sequence[Mapping[str, object]], output: Path
) -> Path:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "详评模板要素"
    sheet.append(WORKBOOK_COLUMNS)
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="3A9B8F")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in rows:
        sheet.append([row.get(column, "") for column in WORKBOOK_COLUMNS])
    title_fill = PatternFill("solid", fgColor="E6F4F1")
    for index, row in enumerate(rows, start=2):
        if row.get("层级") == 1:
            for cell in sheet[index]:
                cell.fill = title_fill
                cell.font = Font(bold=True)
    widths = (6, 30, 60, 8, 12, 10, 10, 12, 10, 10, 10, 20, 12)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return output


def read_template_workbook(path: Path) -> list[dict[str, Any]]:
    sheet = openpyxl.load_workbook(path, data_only=True).active
    rows = sheet.iter_rows(values_only=True)
    try:
        header_row = next(rows)
    except StopIteration as exc:
        raise ValueError("Excel 没有表头") from exc
    headers = [str(value).strip() if value is not None else "" for value in header_row]
    missing = [column for column in WORKBOOK_COLUMNS if column not in headers]
    if missing:
        raise ValueError(f"Excel 缺少必要列：{'、'.join(missing)}")
    output: list[dict[str, Any]] = []
    for row_number, values in enumerate(rows, start=2):
        if all(value is None or not str(value).strip() for value in values):
            continue
        row = {headers[index]: values[index] for index in range(min(len(headers), len(values)))}
        row["__row_number__"] = row_number
        output.append(row)
    return output
