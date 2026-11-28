"""Deterministic, human-reviewable outputs for template comparison.

The workbooks in this module deliberately keep the raw website detail grid separate
from the normalized model used for strict comparison.  Reviewers can therefore see
the downloaded data exactly as the website supplied it, while the comparison remains
explicit about normalized values and incomplete data.

Migrated from Mac legacy commit 558aaa00 on 2026-09-02.
"""
from __future__ import annotations

import json
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from math import isfinite
from pathlib import Path
from typing import Any, Mapping, Sequence

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .core import (
    ComparisonResult,
    RemoteTemplatePayload,
    ScoreItem,
    TemplateDocument,
    safe_filename,
    sanitize_remote_payload,
)


STATUS_COLORS = {
    '完全一致': 'C6EFCE',
    '存在差异': 'FFC7CE',
    '数据不完整': 'FFEB9C',
}
DIFF_COLORS = {
    'LOCAL_ONLY': 'DDEBF7',
    'REMOTE_ONLY': 'FCE4D6',
    'PATH_CHANGED': 'FFF2CC',
    'DESCRIPTION_CHANGED': 'F4B183',
    'SCORE_CHANGED': 'FFC7CE',
    'FLAG_CHANGED': 'E4DFEC',
    'ORDER_CHANGED': 'D9EAD3',
    'UNMAPPABLE': 'FFEB9C',
}

HEADER_FILL = PatternFill('solid', fgColor='1F4E78')
HEADER_FONT = Font(bold=True, color='FFFFFF')
HEADER_ALIGNMENT = Alignment(horizontal='center', vertical='center', wrap_text=True)
BODY_ALIGNMENT = Alignment(vertical='top', wrap_text=True)

ITEM_HEADERS = (
    '序号', '来源定位', '父级路径（原始）', '父级路径（标准化）',
    '评分说明（原始）', '评分说明（标准化）',
    '扣分项（原始）', '扣分项（标准化）',
    '可改默认分（原始）', '可改默认分（标准化）',
    '默认分（原始）', '默认分（标准化）',
    '最高分（原始）', '最高分（标准化）',
    '最低分（原始）', '最低分（标准化）',
    '分数类型（原始）', '分数类型（标准化）',
    '级差（原始）', '级差（标准化）',
    '分数序列（原始）', '分数序列（标准化）',
    'AI分数类型（原始）', 'AI分数类型（标准化）',
    '缺失字段',
)
ITEM_WIDTHS = (8, 18, 28, 28, 36, 36, 14, 16, 16, 18, 16, 18, 16, 18,
               16, 18, 16, 18, 16, 18, 20, 20, 18, 20, 24)
SUMMARY_HEADERS = (
    '本地文件', '搜索名称', '网站模板名称', '版本', '模板ID', '类型', '分类',
    '名称相似度', '本地打分项数', '网站打分项数', '完全一致项数', '差异项数',
    '机器结论', '对比报告', '错误信息',
)
_EXCEL_LITERAL_PREFIXES = ('=', '+', '-', '@')


@dataclass(frozen=True)
class ReportPaths:
    remote_workbook: Path
    comparison_workbook: Path
    raw_json: Path


def _text(value: Any) -> Any:
    """Keep text and numbers reviewable without leaking Python representation."""
    if value is None:
        return ''
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bool):
        return '是' if value else '否'
    if isinstance(value, (tuple, list)):
        return ' > '.join(str(part) for part in value)
    if isinstance(value, Mapping):
        return _stable_json_text(value)
    return value


def _json_value(value: Any, active_containers: set[int] | None = None) -> Any:
    """Convert only deliberately safe values without inspecting unknown objects."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if isfinite(value) else '<omitted:float>'
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, BaseException) or _is_request_response_like(value):
        return f'<omitted:{type(value).__name__}>'
    if isinstance(value, (Mapping, tuple, list, set, frozenset)):
        active = active_containers if active_containers is not None else set()
        container_id = id(value)
        if container_id in active:
            return '<cyclic-reference>'
        active.add(container_id)
        try:
            if isinstance(value, Mapping):
                return {
                    key: _json_value(nested, active)
                    for key, nested in value.items()
                    if isinstance(key, str)
                }
            if isinstance(value, (tuple, list)):
                return [_json_value(nested, active) for nested in value]
            converted = [_json_value(nested, active) for nested in value]
            return sorted(
                converted,
                key=lambda nested: json.dumps(
                    nested, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                ),
            )
        finally:
            active.remove(container_id)
    return f'<omitted:{type(value).__name__}>'


def _is_request_response_like(value: Any) -> bool:
    type_name = type(value).__name__.casefold()
    return 'request' in type_name or 'response' in type_name


def _stable_json_text(value: Any) -> str:
    return json.dumps(
        _json_value(value), ensure_ascii=False, sort_keys=True, separators=(',', ':'),
    )


def _append_row(
    worksheet: openpyxl.worksheet.worksheet.Worksheet,
    values: Sequence[Any],
) -> None:
    """Write one row, forcing formula-looking untrusted strings to literal text."""
    worksheet.append(list(values))
    for cell in worksheet[worksheet.max_row]:
        if isinstance(cell.value, str) and cell.value.startswith(_EXCEL_LITERAL_PREFIXES):
            cell.data_type = 's'


def _item_raw_value(item: ScoreItem, field: str) -> Any:
    if field in item.raw_payload:
        return item.raw_payload[field]
    return getattr(item, field)


def _item_values(item: ScoreItem) -> list[Any]:
    fields = (
        'minus_flag', 'editable_default_flag', 'default_score', 'highest_score',
        'lowest_score', 'score_type', 'level_difference', 'score_sequence',
        'ai_score_type',
    )
    values: list[Any] = [
        item.order,
        item.source_ref,
        _text(item.parent_path_raw),
        _text(item.parent_path_norm),
        item.description_raw,
        item.description_norm,
    ]
    for field in fields:
        values.extend((_text(_item_raw_value(item, field)), _text(getattr(item, field))))
    values.append(', '.join(sorted(item.missing_fields)))
    return values


def _format_sheet(
    worksheet: openpyxl.worksheet.worksheet.Worksheet,
    headers: Sequence[Any],
    widths: Sequence[float] | None = None,
) -> None:
    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = HEADER_ALIGNMENT
    for row in worksheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = BODY_ALIGNMENT
    worksheet.freeze_panes = 'A2'
    worksheet.auto_filter.ref = f'A1:{get_column_letter(max(1, len(headers)))}{max(1, worksheet.max_row)}'
    for index, width in enumerate(widths or (), start=1):
        worksheet.column_dimensions[get_column_letter(index)].width = width
    for index in range(len(widths or ()) + 1, len(headers) + 1):
        worksheet.column_dimensions[get_column_letter(index)].width = 18
    worksheet.row_dimensions[1].height = 32


def _write_item_sheet(
    workbook: openpyxl.Workbook,
    title: str,
    document: TemplateDocument,
) -> openpyxl.worksheet.worksheet.Worksheet:
    worksheet = workbook.create_sheet(title)
    _append_row(worksheet, ITEM_HEADERS)
    for item in document.items:
        _append_row(worksheet, _item_values(item))
    _format_sheet(worksheet, ITEM_HEADERS, ITEM_WIDTHS)
    return worksheet


def _save_workbook(workbook: openpyxl.Workbook, path: Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=target.parent, prefix=f'.{target.name}.', suffix='.tmp',
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        workbook.save(temporary)
        os.replace(temporary, target)
        return target
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _atomic_write_text(path: Path, text: str, *, encoding: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=target.parent, prefix=f'.{target.name}.', suffix='.tmp',
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, 'w', encoding=encoding) as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        return target
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def write_local_standardized(document: TemplateDocument, path: Path) -> Path:
    """Write one local document as a raw-plus-normalized structured worksheet."""
    target = Path(path)
    workbook = openpyxl.Workbook()
    try:
        default = workbook.active
        workbook.remove(default)
        _write_item_sheet(workbook, '本地模板', document)
        return _save_workbook(workbook, target)
    finally:
        workbook.close()


def _detail_column(column: Any) -> tuple[str, str]:
    if isinstance(column, Mapping):
        header = next((column[key] for key in ('title', 'name', 'label', 'dataIndex', 'field', 'key')
                       if column.get(key) is not None), '')
        field = next((column[key] for key in ('dataIndex', 'field', 'key', 'name', 'title', 'label')
                      if column.get(key) is not None), header)
        return str(header), str(field)
    return str(column), str(column)


def _write_remote_workbook(payload: RemoteTemplatePayload, path: Path) -> Path:
    columns = tuple(_detail_column(column) for column in payload.detail_columns)
    workbook = openpyxl.Workbook()
    try:
        worksheet = workbook.active
        worksheet.title = '网站模板'
        headers = [header for header, _field in columns]
        _append_row(worksheet, headers)
        for row in payload.detail_grid:
            _append_row(worksheet, [
                _detail_cell_text(row.get(field))
                for _header, field in columns
            ])
        _format_sheet(
            worksheet,
            headers,
            tuple(max(16, min(40, len(header) * 2 + 12)) for header in headers),
        )
        return _save_workbook(workbook, path)
    finally:
        workbook.close()


def _detail_cell_text(value: Any) -> str:
    """Preserve raw scalar text; encode structured cells as stable JSON text."""
    if value is None:
        return ''
    if isinstance(value, (Mapping, tuple, list, set, frozenset)):
        return _stable_json_text(value)
    converted = _json_value(value)
    return converted if isinstance(converted, str) else str(converted)


def write_template_elements(payload: RemoteTemplatePayload, path: Path) -> Path:
    """Write website assessment elements in the horizontal layout used by tool 01."""

    field_names = sorted({
        str(field)
        for detail_row in payload.detail_grid
        if isinstance(detail_row, Mapping)
        for field in detail_row.keys()
    })
    element_count = max(1, len(payload.detail_grid))
    workbook = openpyxl.Workbook()
    try:
        worksheet = workbook.active
        worksheet.title = '评审要素'
        worksheet.merge_cells(
            start_row=1, start_column=1, end_row=1, end_column=element_count,
        )
        worksheet.cell(1, 1, f'{payload.meta.name}-评审要素')
        worksheet.cell(1, 1).font = Font(name='宋体', size=20, bold=True)
        worksheet.cell(1, 1).alignment = HEADER_ALIGNMENT
        worksheet.merge_cells(
            start_row=2, start_column=1, end_row=2, end_column=element_count,
        )
        worksheet.cell(2, 1, '评审要素')
        worksheet.cell(2, 1).font = Font(name='宋体', size=9, bold=True)
        worksheet.cell(2, 1).alignment = HEADER_ALIGNMENT

        element_alignment = Alignment(
            horizontal='center', vertical='center', wrap_text=True,
        )
        thin = Side(style='thin', color='000000')
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for row_index, field in enumerate(field_names, start=3):
            for column_index, detail_row in enumerate(payload.detail_grid, start=1):
                cell = worksheet.cell(
                    row_index,
                    column_index,
                    _detail_cell_text(detail_row.get(field)),
                )
                if isinstance(cell.value, str) and cell.value.startswith(
                    _EXCEL_LITERAL_PREFIXES
                ):
                    cell.data_type = 's'
                cell.font = Font(name='宋体', size=9)
                cell.alignment = element_alignment
            worksheet.row_dimensions[row_index].height = 50

        last_row = max(2, 2 + len(field_names))
        for row in worksheet.iter_rows(
            min_row=2, max_row=last_row, min_col=1, max_col=element_count,
        ):
            for cell in row:
                cell.border = border
        worksheet.row_dimensions[2].height = 50
        for column_index in range(1, element_count + 1):
            worksheet.column_dimensions[get_column_letter(column_index)].width = 28
        worksheet.freeze_panes = 'A3'
        return _save_workbook(workbook, Path(path))
    finally:
        workbook.close()


def _write_conclusion_sheet(
    workbook: openpyxl.Workbook,
    local: TemplateDocument,
    payload: RemoteTemplatePayload,
    result: ComparisonResult,
) -> None:
    worksheet = workbook.active
    worksheet.title = '结论'
    headers = ('项目', '值')
    _append_row(worksheet, headers)
    rows = (
        ('机器结论', result.status.value),
        ('本地模板', local.display_name),
        ('网站模板', payload.meta.name),
        ('版本', payload.meta.version),
        ('模板ID', payload.meta.template_id),
        ('本地打分项数', len(result.local.items)),
        ('网站打分项数', len(result.remote.items)),
        ('完全一致项数', result.exact_count),
        ('差异项数', len(result.differences)),
    )
    for row in rows:
        _append_row(worksheet, row)
    status_cell = worksheet.cell(row=2, column=2)
    status_cell.fill = PatternFill('solid', fgColor=STATUS_COLORS[result.status.value])
    status_cell.font = Font(bold=True)
    _format_sheet(worksheet, headers, (22, 44))


def _write_difference_sheet(workbook: openpyxl.Workbook, result: ComparisonResult) -> None:
    headers = ('差异类型', '本地序号', '网站序号', '字段', '本地值（原始/比较值）', '网站值（原始/比较值）')
    worksheet = workbook.create_sheet('差异明细')
    _append_row(worksheet, headers)
    for difference in result.differences:
        _append_row(worksheet, (
            difference.kind,
            difference.local_order if difference.local_order is not None else '',
            difference.remote_order if difference.remote_order is not None else '',
            difference.field,
            _text(difference.local_value),
            _text(difference.remote_value),
        ))
        fill = PatternFill('solid', fgColor=DIFF_COLORS.get(difference.kind, 'FFFFFF'))
        for cell in worksheet[worksheet.max_row]:
            cell.fill = fill
    _format_sheet(worksheet, headers, (22, 14, 14, 24, 42, 42))


def _write_standardized_comparison_sheet(
    workbook: openpyxl.Workbook,
    result: ComparisonResult,
) -> None:
    headers = (
        '序号', '本地父级路径（原始）', '网站父级路径（原始）',
        '本地评分说明（原始）', '网站评分说明（原始）',
        '本地评分说明（标准化）', '网站评分说明（标准化）',
        '本地缺失字段', '网站缺失字段',
    )
    worksheet = workbook.create_sheet('标准化对照')
    _append_row(worksheet, headers)
    rows = max(len(result.local.items), len(result.remote.items))
    for index in range(rows):
        local_item = result.local.items[index] if index < len(result.local.items) else None
        remote_item = result.remote.items[index] if index < len(result.remote.items) else None
        _append_row(worksheet, (
            index + 1,
            _text(local_item.parent_path_raw) if local_item else '',
            _text(remote_item.parent_path_raw) if remote_item else '',
            local_item.description_raw if local_item else '',
            remote_item.description_raw if remote_item else '',
            local_item.description_norm if local_item else '',
            remote_item.description_norm if remote_item else '',
            ', '.join(sorted(local_item.missing_fields)) if local_item else '',
            ', '.join(sorted(remote_item.missing_fields)) if remote_item else '',
        ))
    _format_sheet(worksheet, headers, (8, 28, 28, 36, 36, 32, 32, 24, 24))


def _candidate_directory(payload: RemoteTemplatePayload, candidate_dir: Path) -> Path:
    meta = payload.meta
    name = _candidate_component(meta.name)
    version = _candidate_component(meta.version)
    template_id = _candidate_component(meta.template_id)
    return Path(candidate_dir) / f'{name}_v{version}_{template_id}'


def _candidate_component(value: Any) -> str:
    """Keep readable safe components, disambiguating only lossy sanitization."""
    original = str(value or '')
    cleaned = safe_filename(value)
    if cleaned == original:
        return cleaned
    digest = hashlib.sha256(original.encode('utf-8')).hexdigest()[:12]
    return f'{cleaned}__{digest}'


def _validate_candidate_identity(
    payload: RemoteTemplatePayload,
    result: ComparisonResult,
) -> None:
    expected_source = f'remote:{payload.meta.template_id}'
    if result.remote.source != expected_source:
        raise ValueError(
            'Comparison result remote identity does not match payload metadata: '
            f'expected {expected_source!r}, got {result.remote.source!r}'
        )


def write_candidate_reports(
    local: TemplateDocument,
    payload: RemoteTemplatePayload,
    result: ComparisonResult,
    candidate_dir: Path,
) -> ReportPaths:
    """Write the three review artifacts for one deterministic local/candidate pair."""
    _validate_candidate_identity(payload, result)
    target_dir = _candidate_directory(payload, Path(candidate_dir))
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if target_dir.exists():
        raise FileExistsError(f'candidate report directory exists: {target_dir}')
    staging_dir = Path(tempfile.mkdtemp(
        dir=target_dir.parent, prefix=f'.{target_dir.name}.',
    ))
    try:
        _write_remote_workbook(payload, staging_dir / '网站模板.xlsx')

        workbook = openpyxl.Workbook()
        try:
            _write_conclusion_sheet(workbook, local, payload, result)
            _write_difference_sheet(workbook, result)
            _write_item_sheet(workbook, '本地模板', result.local)
            _write_item_sheet(workbook, '网站模板', result.remote)
            _write_standardized_comparison_sheet(workbook, result)
            _save_workbook(workbook, staging_dir / '对比报告.xlsx')
        finally:
            workbook.close()

        sanitized = sanitize_remote_payload(payload.raw)
        _atomic_write_text(
            staging_dir / '网站原始数据.json',
            json.dumps(
                _json_value(sanitized), ensure_ascii=False, indent=2,
                sort_keys=True,
            ),
            encoding='utf-8',
        )
        os.replace(staging_dir, target_dir)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    return ReportPaths(
        target_dir / '网站模板.xlsx',
        target_dir / '对比报告.xlsx',
        target_dir / '网站原始数据.json',
    )


def write_summary(rows: Sequence[Mapping[str, Any]], path: Path) -> Path:
    """Write exactly one row for every local/candidate mapping supplied by the caller."""
    extras: list[str] = []
    for row in rows:
        for key in row:
            if key not in SUMMARY_HEADERS and key not in extras:
                extras.append(str(key))
    headers = SUMMARY_HEADERS + tuple(extras)
    workbook = openpyxl.Workbook()
    try:
        worksheet = workbook.active
        worksheet.title = '汇总'
        _append_row(worksheet, headers)
        for row in rows:
            _append_row(worksheet, [_text(row.get(header, '')) for header in headers])
        _format_sheet(worksheet, headers, tuple(20 for _header in headers))
        status_column = headers.index('机器结论') + 1
        for row_number in range(2, worksheet.max_row + 1):
            status = worksheet.cell(row=row_number, column=status_column).value
            color = STATUS_COLORS.get(status)
            if color:
                worksheet.cell(row=row_number, column=status_column).fill = PatternFill('solid', fgColor=color)
        return _save_workbook(workbook, Path(path))
    finally:
        workbook.close()
