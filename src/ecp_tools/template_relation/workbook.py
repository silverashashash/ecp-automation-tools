from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HEADERS = [
    "分标编号", "分标名称", "分包名称",
    "商务初评模板", "技术初评模板", "商务详评模板", "技术详评模板", "价格模板",
    "维护价格参数", "商务权重", "技术权重", "价格权重",
]
ROW_KEYS = [
    "subbid_code", "subbid_name", "package_name",
    "business_preliminary", "technical_preliminary", "business_detailed",
    "technical_detailed", "price_template", "price_parameters",
    "business_weight", "technical_weight", "price_weight",
]
WIDTHS = [24, 18, 22, 30, 30, 30, 30, 26, 32, 12, 12, 12]


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _format_sheet(ws, color: str) -> None:
    fill = PatternFill("solid", fgColor=color)
    font = Font(bold=True, color="FFFFFF")
    for index, header in enumerate(HEADERS, start=1):
        cell = ws.cell(1, index, header)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center")
        ws.column_dimensions[get_column_letter(index)].width = WIDTHS[index - 1]
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}1"


def write_import_workbook(packages: Sequence[Mapping[str, Any]], output: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "关联模板"
    _format_sheet(ws, "4F81BD")
    for row_number, item in enumerate(packages, start=2):
        ws.cell(row_number, 1, _text(item.get("SUBBIDCODE")))
        ws.cell(row_number, 2, _text(item.get("SUBBIDNAME")))
        ws.cell(row_number, 3, _text(item.get("BIDPKGNAME")))
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)


def read_relation_workbook(path: Path) -> list[dict[str, Any]]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    headers = [_text(cell.value) for cell in next(ws.iter_rows(min_row=1, max_row=1))]
    missing = [header for header in HEADERS if header not in headers]
    if missing:
        raise ValueError(f"导入表缺少列：{'、'.join(missing)}")
    indexes = [headers.index(header) for header in HEADERS]
    rows: list[dict[str, Any]] = []
    for row_number, cells in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        values = [_text(cells[index]) if index < len(cells) else "" for index in indexes]
        if not any(values):
            continue
        rows.append({"row_number": row_number, **dict(zip(ROW_KEYS, values))})
    if not rows:
        raise ValueError("导入表没有可处理的数据行")
    if len(rows) > 2_000:
        raise ValueError("导入表超过 2000 行")
    return rows


def write_verification_workbook(records: Sequence[Mapping[str, Any]], output: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "关联核对"
    _format_sheet(ws, "C0504D")
    for row_number, item in enumerate(records, start=2):
        for column, key in enumerate(ROW_KEYS, start=1):
            ws.cell(row_number, column, _text(item.get(key)))
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
