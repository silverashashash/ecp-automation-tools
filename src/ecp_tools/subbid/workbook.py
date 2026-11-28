from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .models import SubbidSnapshot


HEADERS = ("分标名称", "分标编号", "采购申请标识", "包序")


def build_material_rows(snapshot: SubbidSnapshot) -> tuple[list[dict[str, str]], dict[str, int]]:
    subbid_lookup = {
        item.subbid_id: (item.subbid_name, item.subbid_code)
        for item in snapshot.subbids
        if item.subbid_id
    }
    grouped: dict[str, list] = {}
    skipped = 0
    for material in snapshot.materials:
        if not material.request_code:
            skipped += 1
            continue
        grouped.setdefault(material.request_code, []).append(material)

    rows: list[dict[str, str]] = []
    ambiguous = 0
    for request_code, materials in grouped.items():
        assigned_ids = {item.current_subbid_id for item in materials if item.current_subbid_id}
        subbid_name = ""
        subbid_code = ""
        if len(assigned_ids) == 1:
            assigned_id = next(iter(assigned_ids))
            subbid_name, subbid_code = subbid_lookup.get(assigned_id, ("", ""))
            if not subbid_name:
                subbid_name = materials[0].current_subbid_name
        elif len(assigned_ids) > 1:
            ambiguous += 1
        rows.append(
            {
                HEADERS[0]: subbid_name,
                HEADERS[1]: subbid_code,
                HEADERS[2]: request_code,
                HEADERS[3]: "",
            }
        )

    if not rows:
        raise ValueError("该项目没有可生成的物料数据")
    rows.sort(
        key=lambda row: (
            not bool(row[HEADERS[1]] or row[HEADERS[0]]),
            row[HEADERS[1]],
            row[HEADERS[0]],
            row[HEADERS[2]],
        )
    )
    return rows, {
        "output_rows": len(rows),
        "skipped_missing_request_code": skipped,
        "ambiguous_request_codes": ambiguous,
    }


def write_material_workbook(snapshot: SubbidSnapshot, output_path: Path) -> dict[str, int]:
    rows, stats = build_material_rows(snapshot)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "物料分标分包"
    fill = PatternFill("solid", fgColor="3A9B8F")
    for column, header in enumerate(HEADERS, 1):
        cell = sheet.cell(1, column, header)
        cell.fill = fill
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center")
    for row_index, row in enumerate(rows, 2):
        for column_index, header in enumerate(HEADERS, 1):
            cell = sheet.cell(row_index, column_index, row[header])
            cell.number_format = "@"
    for column, width in {"A": 28, "B": 30, "C": 26, "D": 10}.items():
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:D{len(rows) + 1}"
    workbook.save(output_path)
    workbook.close()
    return stats
