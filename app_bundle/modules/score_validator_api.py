from __future__ import annotations

import datetime
import os
import threading
from copy import copy
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

MODULE_META = {
    "name": "score_validator_api",
    "description": "03 打分模板校验工具（纯本地离线，1:1 复刻 validator_core.py，支持自定义分差阈值）",
}

router = APIRouter(prefix="/api/v1/score-validator", tags=["score_validator"])

_LOCK = threading.Lock()
_FILES: dict[str, dict[str, Any]] = {}


def _register_file(path: Path, filename: str, kind: str) -> dict[str, Any]:
    file_id = f"sv_{uuid4().hex[:12]}"
    rec = {
        "file_id": file_id,
        "filename": filename,
        "path": str(path),
        "kind": kind,
        "download_url": f"/api/v1/score-validator/files/{file_id}/download",
    }
    with _LOCK:
        _FILES[file_id] = rec
    return {k: v for k, v in rec.items() if k != "path"}


def _get_file_path(file_id: str) -> Path:
    with _LOCK:
        rec = _FILES.get(file_id)
    if not rec:
        raise HTTPException(status_code=404, detail="所选客观分对照表不存在或服务已重启，请重新生成或上传。")
    p = Path(rec["path"])
    if not p.is_file():
        raise HTTPException(status_code=404, detail="文件已被清理，请重新生成或上传。")
    return p


def _is_highlighted(cell) -> bool:
    fill = cell.fill
    if fill is None or fill.patternType in (None, "none"):
        return False
    fg = fill.fgColor
    if fg is None:
        return False
    if fg.type == "rgb":
        rgb = fg.rgb
        return rgb not in (None, "00000000", "FFFFFFFF")
    if fg.type == "theme":
        return fg.theme not in (0, 1)
    if fg.type == "indexed":
        return fg.indexed != 64
    return True


def _is_empty(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str) and not val.strip():
        return True
    return False


def _to_number(val: Any) -> float | None:
    if _is_empty(val):
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return None


def _normalize_cell_value(val: Any) -> Any:
    if _is_empty(val):
        return ""
    num = _to_number(val)
    if num is not None:
        return int(num) if num.is_integer() else round(num, 6)
    return str(val).strip()


def _read_sheet_table(path: Path, sheet_name: str, elem_row_1based: int) -> tuple[list[str], list[list[Any]]]:
    """1:1 复刻 validator_core._read_sheet：按指定表头行读取、补全末尾 Unnamed 列、跳过伪数据行。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet_name not in wb.sheetnames:
            raise ValueError(f"文件 {path.name} 缺少工作表「{sheet_name}」")
        ws = wb[sheet_name]
        raw_rows = [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()

    header_idx = elem_row_1based - 1
    if header_idx < 0 or header_idx >= len(raw_rows):
        raise ValueError(f"工作表「{sheet_name}」行数不足，无法读取第 {elem_row_1based} 行作为打分要素行")

    raw_headers = raw_rows[header_idx]
    col_count = max((len(r) for r in raw_rows), default=len(raw_headers))
    cols: list[str] = []
    seen_names: dict[str, int] = {}
    for i in range(col_count):
        v = raw_headers[i] if i < len(raw_headers) else None
        if _is_empty(v):
            name = f"Unnamed: {i}"
        else:
            base = str(v).strip()
            cnt = seen_names.get(base, 0)
            seen_names[base] = cnt + 1
            name = base if cnt == 0 else f"{base}.{cnt}"
        cols.append(name)

    # 找真实数据起始行：raw[idx][0] == 1
    hnum: int | None = None
    for idx, row in enumerate(raw_rows):
        if not row:
            continue
        first = _to_number(row[0])
        if first == 1.0:
            hnum = idx
            break

    data_rows = raw_rows[header_idx + 1 :]
    if hnum is not None and hnum > header_idx:
        supp = raw_rows[hnum - 1]
        for i, c in enumerate(cols):
            if c.startswith("Unnamed:") and i < len(supp) and not _is_empty(supp[i]):
                cols[i] = str(supp[i]).strip()
        data_rows = raw_rows[hnum:]

    # 过滤末尾全空行
    cleaned_rows: list[list[Any]] = []
    for r in data_rows:
        padded = list(r) + [None] * max(0, len(cols) - len(r))
        if any(not _is_empty(v) for v in padded):
            cleaned_rows.append(padded[: len(cols)])
    return cols, cleaned_rows


def _compare_sheet_tables(
    tables: list[tuple[str, list[str], list[list[Any]]]],
    columns_to_compare: list[str],
    *,
    is_total: bool = False,
    max_total_diff: float = 7.0,
) -> list[dict[str, Any]]:
    """1:1 复刻 validator_core.compare_tables。"""
    if not tables or not columns_to_compare:
        msg_0 = (
            f"所有投标人的总分差值都在{max_total_diff:g}（含）以内"
            if is_total
            else "所有表格在指定列中完全一样"
        )
        return [{"行号": 0, "列名": "无", "差异说明": msg_0}]

    base_rows = len(tables[0][2])
    if not all(len(t[2]) == base_rows for t in tables):
        raise ValueError("所有专家打分表在同一工作表中的有效行数不一致，请先检查表格完整性")

    col_index_maps = [{name: idx for idx, name in enumerate(t[1])} for t in tables]
    for c in columns_to_compare:
        if not all(c in m for m in col_index_maps):
            raise ValueError(f"部分专家打分表缺少列「{c}」")

    def _meta_val(row: list[Any], idx: int) -> str:
        return "" if idx >= len(row) or _is_empty(row[idx]) else str(row[idx]).strip()

    diff_report: list[dict[str, Any]] = []
    for col in columns_to_compare:
        for r_idx in range(base_rows):
            cell_values: list[Any] = []
            num_values: list[float] = []
            nan_table_names: list[str] = []
            raw_display: dict[str, Any] = {}

            for t_idx, (t_name, _cols, rows) in enumerate(tables):
                c_idx = col_index_maps[t_idx][col]
                val = rows[r_idx][c_idx]
                if _is_empty(val):
                    if is_total:
                        nan_table_names.append(t_name)
                    norm = ""
                else:
                    norm = _normalize_cell_value(val)
                    num = _to_number(val)
                    if num is not None:
                        num_values.append(num)
                cell_values.append(norm)
                raw_display[t_name] = norm

            base_row = tables[0][2][r_idx]
            meta = {
                "行号": r_idx + 1,
                "标段名称": _meta_val(base_row, 1),
                "包号": _meta_val(base_row, 2),
                "应答人": _meta_val(base_row, 4),
            }

            if is_total and nan_table_names:
                diff_report.append(
                    {
                        "行号": meta["行号"],
                        "列名": "专家未评分",
                        "标段名称": meta["标段名称"],
                        "包号": meta["包号"],
                        "应答人": meta["应答人"],
                        **raw_display,
                        "差异说明": "存在专家未评总分",
                        "差异详情": "未评分专家：" + "、".join(nan_table_names),
                    }
                )
                continue

            unique_values = set(cell_values)
            is_repeat_over_half = any(
                cell_values.count(uv) > int(len(cell_values) / 2) + 1
                for uv in unique_values
            )

            if len(unique_values) > 1:
                if not is_total:
                    diff_points = [
                        f"{tables[i][0]} 的值为：{cell_values[i]}"
                        for i in range(len(cell_values))
                        if 0 < cell_values.count(cell_values[i]) < len(cell_values)
                    ]
                    diff_report.append(
                        {
                            "行号": meta["行号"],
                            "列名": col,
                            "标段名称": meta["标段名称"],
                            "包号": meta["包号"],
                            "应答人": meta["应答人"],
                            **raw_display,
                            "差异说明": f"该列在不同表格中有{len(unique_values)}种不同的值",
                            "差异详情": "\n".join(diff_points) if diff_points else "无法确定具体差异点",
                        }
                    )
                else:
                    if is_repeat_over_half:
                        diff_report.append(
                            {
                                "行号": meta["行号"],
                                "列名": "总分重复大于半数",
                                "标段名称": meta["标段名称"],
                                "包号": meta["包号"],
                                "应答人": meta["应答人"],
                                **raw_display,
                                "差异说明": "总分重复大于半数",
                                "差异详情": "总分重复大于半数",
                            }
                        )
                    if len(num_values) >= 2:
                        delta_m = round(max(num_values) - min(num_values), 6)
                        if delta_m > max_total_diff:
                            diff_report.append(
                                {
                                    "行号": meta["行号"],
                                    "列名": "总分分差",
                                    "标段名称": meta["标段名称"],
                                    "包号": meta["包号"],
                                    "应答人": meta["应答人"],
                                    **raw_display,
                                    "差异说明": f"总分差值存在分差超过{max_total_diff:g}分的数据",
                                    "差异详情": f"最高分{max(num_values):g}，最低分{min(num_values):g}，分差{delta_m:g}",
                                }
                            )

    if diff_report:
        return diff_report
    msg_0 = (
        f"所有投标人的总分差值都在{max_total_diff:g}（含）以内"
        if is_total
        else "所有表格在指定列中完全一样"
    )
    return [{"行号": 0, "列名": "无", "差异说明": msg_0}]


def _write_report_workbook(sheet_reports: list[tuple[str, list[dict[str, Any]]]], out_path: Path) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    header_fill = PatternFill("solid", fgColor="3A9B8F")
    for sheet_name, rows in sheet_reports:
        ws = wb.create_sheet(title=sheet_name[:31])
        headers = list(rows[0].keys()) if rows else ["行号", "列名", "差异说明"]
        for c_idx, h in enumerate(headers, 1):
            cell = ws.cell(1, c_idx, h)
            cell.fill = header_fill
            cell.font = Font(bold=True, color="FFFFFF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for r_idx, row in enumerate(rows, 2):
            for c_idx, h in enumerate(headers, 1):
                cell = ws.cell(r_idx, c_idx, row.get(h, ""))
                cell.alignment = Alignment(vertical="center", wrap_text=(h in ("差异说明", "差异详情")))
        ws.freeze_panes = "A2"
    wb.save(out_path)
    wb.close()


@router.post("/generate-lookup")
async def generate_lookup(
    request: Request,
    elem_row: Annotated[int, Form()] = 4,
    source_file: Annotated[UploadFile, File()] = ...,
) -> dict[str, Any]:
    if elem_row < 1 or elem_row > 100:
        raise HTTPException(status_code=400, detail="打分要素所在行号必须在 1–100 之间")
    if not source_file.filename or not source_file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的打分表或已标黄空白模板")

    container = request.app.state.container
    work_dir = container.settings.upload_root / "score_validator" / uuid4().hex[:8]
    work_dir.mkdir(parents=True, exist_ok=True)
    src_path = work_dir / os.path.basename(source_file.filename)
    content = await source_file.read(container.settings.max_upload_bytes + 1)
    if len(content) > container.settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="上传文件超过大小限制")
    src_path.write_bytes(content)

    out_dir = container.settings.report_root / "score_validator"
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    out_path = out_dir / f"客观分对照表_{ts}.xlsx"

    try:
        src_wb = load_workbook(src_path)
        out_wb = Workbook()
        out_wb.remove(out_wb.active)
        sheets_summary = []
        for sh_name in src_wb.sheetnames:
            src_ws = src_wb[sh_name]
            out_ws = out_wb.create_sheet(title=sh_name[:31])
            out_ws["A1"] = "打分要素"
            out_ws["B1"] = "是否客观"
            out_row = 2
            obj_items = []
            total_items = 0
            for cell in src_ws[elem_row]:
                val = cell.value
                if val is None or (isinstance(val, str) and not val.strip()):
                    continue
                total_items += 1
                highlighted = _is_highlighted(cell)
                out_ws.cell(row=out_row, column=1, value=val)
                out_ws.cell(row=out_row, column=2, value="是" if highlighted else "否")
                if highlighted:
                    out_ws.cell(row=out_row, column=1).fill = copy(cell.fill)
                    obj_items.append(str(val).strip())
                out_row += 1
            sheets_summary.append(
                {
                    "sheet_name": sh_name,
                    "total_elements": total_items,
                    "objective_count": len(obj_items),
                    "objective_items": obj_items,
                }
            )
        out_wb.save(out_path)
        src_wb.close()
        out_wb.close()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成客观分对照表失败：{exc}") from exc

    file_meta = _register_file(out_path, out_path.name, "lookup")
    return {
        "lookup_file": file_meta,
        "elem_row": elem_row,
        "sheets": sheets_summary,
    }


@router.post("/upload-lookup")
async def upload_lookup(
    request: Request,
    lookup_file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    if not lookup_file.filename or not lookup_file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="客观分对照表必须为 .xlsx 格式")
    container = request.app.state.container
    target_dir = container.settings.upload_root / "score_validator" / "lookups"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = os.path.basename(lookup_file.filename)
    saved_path = target_dir / f"{uuid4().hex[:8]}_{safe_name}"
    content = await lookup_file.read(container.settings.max_upload_bytes + 1)
    if len(content) > container.settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="上传文件超过大小限制")
    saved_path.write_bytes(content)
    return {"lookup_file": _register_file(saved_path, safe_name, "lookup")}


@router.post("/validate")
async def validate_scores(
    request: Request,
    elem_row: Annotated[int, Form()] = 4,
    max_total_diff: Annotated[float, Form()] = 7.0,
    lookup_file_id: Annotated[str, Form()] = "",
    score_files: Annotated[list[UploadFile], File()] = ...,
) -> dict[str, Any]:
    if elem_row < 1 or elem_row > 100:
        raise HTTPException(status_code=400, detail="打分要素所在行号必须在 1–100 之间")
    if max_total_diff < 0:
        raise HTTPException(status_code=400, detail="总分分差预警阈值不能为负数")
    if not score_files or len(score_files) < 2:
        raise HTTPException(status_code=400, detail="请至少上传 2 份专家打分表（.xlsx）进行横向校验")
    if not lookup_file_id:
        raise HTTPException(status_code=400, detail="请先生成或上传客观分对照表")

    lookup_path = _get_file_path(lookup_file_id)
    container = request.app.state.container
    batch_dir = container.settings.upload_root / "score_validator" / f"batch_{uuid4().hex[:8]}"
    batch_dir.mkdir(parents=True, exist_ok=True)

    saved_scores: list[Path] = []
    for upload in score_files:
        fname = upload.filename or ""
        if not fname.lower().endswith(".xlsx") or fname.startswith("~$"):
            continue
        content = await upload.read(container.settings.max_upload_bytes + 1)
        if len(content) > container.settings.max_upload_bytes:
            raise HTTPException(status_code=400, detail=f"{fname} 超过大小限制")
        p = batch_dir / os.path.basename(fname)
        p.write_bytes(content)
        saved_scores.append(p)

    if len(saved_scores) < 2:
        raise HTTPException(status_code=400, detail="有效的 .xlsx 专家打分表不足 2 份")

    try:
        # 1. 读取客观分对照表（每个 sheet 的 '打分要素' -> '是否客观'）
        lookup_wb = load_workbook(lookup_path, read_only=True, data_only=True)
        objective_by_sheet: dict[str, set[str]] = {}
        try:
            for sh in lookup_wb.sheetnames:
                ws = lookup_wb[sh]
                rows = list(ws.iter_rows(values_only=True))
                obj_set: set[str] = set()
                if rows:
                    headers = [str(x or "").strip() for x in rows[0]]
                    elem_idx = headers.index("打分要素") if "打分要素" in headers else 0
                    flag_idx = headers.index("是否客观") if "是否客观" in headers else 1
                    for r in rows[1:]:
                        if elem_idx < len(r) and flag_idx < len(r):
                            if str(r[flag_idx] or "").strip() == "是" and not _is_empty(r[elem_idx]):
                                obj_set.add(str(r[elem_idx]).strip())
                objective_by_sheet[sh] = obj_set
        finally:
            lookup_wb.close()

        # 2. 读取首份打分表的全部 sheet 名
        first_wb = load_workbook(saved_scores[0], read_only=True, data_only=True)
        sheet_names = list(first_wb.sheetnames)
        first_wb.close()

        obj_reports: list[tuple[str, list[dict[str, Any]]]] = []
        tot_reports: list[tuple[str, list[dict[str, Any]]]] = []
        sheet_summaries = []

        for sh in sheet_names:
            tables: list[tuple[str, list[str], list[list[Any]]]] = []
            for p in saved_scores:
                cols, rows = _read_sheet_table(p, sh, elem_row)
                tables.append((p.stem, cols, rows))

            base_headers = tables[0][1][6:]
            obj_set = objective_by_sheet.get(sh, set())
            target_headers = [h for h in base_headers if h in obj_set]
            total_headers = [h for h in base_headers if "合计" in str(h)]

            res_obj = _compare_sheet_tables(tables, target_headers, is_total=False)
            res_tot = _compare_sheet_tables(
                tables, total_headers, is_total=True, max_total_diff=max_total_diff
            )
            obj_reports.append((sh, res_obj))
            tot_reports.append((sh, res_tot))

            obj_issues = 0 if (len(res_obj) == 1 and res_obj[0].get("行号") == 0) else len(res_obj)
            tot_issues = 0 if (len(res_tot) == 1 and res_tot[0].get("行号") == 0) else len(res_tot)
            sheet_summaries.append(
                {
                    "sheet_name": sh,
                    "objective_columns": len(target_headers),
                    "total_columns": len(total_headers),
                    "objective_issues": obj_issues,
                    "total_issues": tot_issues,
                    "objective_rows": res_obj[:100],
                    "total_rows": res_tot[:100],
                }
            )

        out_dir = container.settings.report_root / "score_validator"
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        obj_path = out_dir / f"客观分结果表{ts}.xlsx"
        tot_path = out_dir / f"总分结果表{ts}.xlsx"
        _write_report_workbook(obj_reports, obj_path)
        _write_report_workbook(tot_reports, tot_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"校验失败：{exc}") from exc

    return {
        "file_count": len(saved_scores),
        "elem_row": elem_row,
        "max_total_diff": max_total_diff,
        "objective_report_file": _register_file(obj_path, obj_path.name, "objective_report"),
        "total_report_file": _register_file(tot_path, tot_path.name, "total_report"),
        "sheets": sheet_summaries,
    }


@router.get("/files/{file_id}/download")
def download_file(file_id: str):
    p = _get_file_path(file_id)
    with _LOCK:
        fname = _FILES[file_id]["filename"]
    return FileResponse(
        path=p,
        filename=fname,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
