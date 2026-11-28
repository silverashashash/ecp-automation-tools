"""Read-only ETP template queries with per-instance caches.

Migrated from Mac legacy commit 558aaa00 on 2026-09-02.  Each instance is owned
by one background worker at a time, so the API object and caches are not shared
between concurrent workers.
"""

from __future__ import annotations

import hashlib
import os
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Protocol

from ecp_tools.storage.artifacts import ArtifactStore
from ecp_tools.tasks.repository import SQLiteTaskRepository

from .core import (
    ComparisonResult,
    RemoteTemplateMeta,
    RemoteTemplatePayload,
    ScoreItem,
    TemplateDocument,
    compare_templates,
    parse_local_template,
    rank_candidates,
    rank_candidates_by_code,
    remote_meta_from_api,
    remote_payload_to_document,
    safe_filename,
    sanitize_remote_payload,
)
from .reports import (
    write_candidate_reports,
    write_local_standardized,
    write_summary,
    write_template_elements,
)


class IncompleteLibraryError(RuntimeError):
    """Raised when a complete remote template library cannot be established."""


_ENABLED_TEMPLATE_USE_FLAG = '130121002'


@dataclass(frozen=True)
class CandidateSelection:
    local_source: str
    template_id: str


@dataclass(frozen=True)
class ComparisonRunRequest:
    """Immutable selected-comparison snapshot passed to a GUI worker."""

    host: str
    documents: Mapping[str, TemplateDocument]
    selections: tuple[CandidateSelection, ...]
    candidate_index: Mapping[str, RemoteTemplateMeta]
    output_root: Path

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            'documents',
            MappingProxyType({
                str(source): (
                    _freeze_document(document)
                    if isinstance(document, TemplateDocument)
                    else document
                )
                for source, document in dict(self.documents).items()
            }),
        )
        object.__setattr__(
            self,
            'selections',
            tuple(
                CandidateSelection(
                    str(selection.local_source), str(selection.template_id),
                )
                for selection in self.selections
            ),
        )
        object.__setattr__(
            self,
            'candidate_index',
            MappingProxyType({
                str(template_id): (
                    _freeze_meta(meta)
                    if isinstance(meta, RemoteTemplateMeta)
                    else meta
                )
                for template_id, meta in dict(self.candidate_index).items()
            }),
        )
        object.__setattr__(self, 'output_root', Path(self.output_root))


@dataclass(frozen=True)
class ComparisonRunResult:
    """Immutable summary of one timestamped selected-comparison run."""

    output_dir: Path
    summary_rows: tuple[Mapping[str, Any], ...]
    errors: tuple[str, ...]
    web_reports: tuple[Mapping[str, Any], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, 'output_dir', Path(self.output_dir))
        object.__setattr__(
            self,
            'summary_rows',
            tuple(_deep_freeze(dict(row)) for row in self.summary_rows),
        )
        object.__setattr__(
            self,
            'errors',
            tuple(
                _sanitize_error_string(error) if isinstance(error, str)
                else str(_deep_freeze(error))
                for error in self.errors
            ),
        )
        object.__setattr__(
            self,
            'web_reports',
            tuple(_deep_freeze(dict(report)) for report in self.web_reports),
        )


@dataclass(frozen=True)
class TemplateExportResult:
    """Files and non-fatal errors from one selected-template export run."""

    output_dir: Path
    files: tuple[Path, ...]
    errors: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, 'output_dir', Path(self.output_dir))
        object.__setattr__(self, 'files', tuple(Path(path) for path in self.files))
        object.__setattr__(
            self,
            'errors',
            tuple(
                _sanitize_error_string(error) if isinstance(error, str)
                else str(_deep_freeze(error))
                for error in self.errors
            ),
        )


@dataclass(frozen=True)
class ComparisonRunProgress:
    """One persisted candidate checkpoint from the active comparison run."""

    result: ComparisonRunResult
    completed: int
    total: int


_comparison_progress_observer: ContextVar[
    Callable[[ComparisonRunProgress], None] | None
] = ContextVar('comparison_progress_observer', default=None)


@contextmanager
def observe_comparison_progress(
    observer: Callable[[ComparisonRunProgress], None],
) -> Iterator[None]:
    """Observe checkpoints in the current worker context only."""

    token = _comparison_progress_observer.set(observer)
    try:
        yield
    finally:
        _comparison_progress_observer.reset(token)


class TemplateApi(Protocol):
    def list_templates(self, page_size: int, page_no: int): ...

    def prefetch_payloads(self, template_ids: Sequence[str]) -> None: ...

    def get_template_tree(self, template_id: str): ...

    def get_template_detail(self, template_id: str): ...


def _deep_freeze(
    value: Any,
    active_containers: set[int] | None = None,
) -> Any:
    if isinstance(value, (Mapping, Sequence, set, frozenset)) and not isinstance(
        value, (str, bytes, bytearray)
    ):
        active = active_containers if active_containers is not None else set()
        container_id = id(value)
        if container_id in active:
            return '<cyclic-reference>'
        active.add(container_id)
        try:
            if isinstance(value, Mapping):
                return MappingProxyType({
                    _deep_freeze(key, active): _deep_freeze(nested, active)
                    for key, nested in value.items()
                })
            if isinstance(value, Sequence):
                return tuple(_deep_freeze(nested, active) for nested in value)
            return frozenset(_deep_freeze(nested, active) for nested in value)
        finally:
            active.remove(container_id)
    if value is None or isinstance(value, (
        str, bytes, bool, int, float, complex, Decimal, Path, Enum,
        date, datetime, time,
    )):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    return f'<omitted:{type(value).__name__}>'


def _freeze_meta(meta: RemoteTemplateMeta) -> RemoteTemplateMeta:
    return RemoteTemplateMeta(
        template_id=meta.template_id,
        name=meta.name,
        version=meta.version,
        template_type=meta.template_type,
        category=meta.category,
        raw=_deep_freeze(sanitize_remote_payload(meta.raw)),
    )


def _meta_identity(meta: RemoteTemplateMeta) -> tuple[Any, ...]:
    return (
        str(meta.template_id),
        meta.name,
        meta.version,
        meta.template_type,
        meta.category,
    )


def _canonical_source(value: str) -> str:
    resolved = Path(value).expanduser().resolve(strict=False)
    normalized = unicodedata.normalize('NFC', os.path.normcase(str(resolved)))
    return normalized.casefold()


def _document_source_matches(
    local_source: str,
    document: TemplateDocument,
) -> bool:
    return (
        local_source == document.source
        or _canonical_source(local_source) == _canonical_source(document.source)
    )


def _freeze_score_item(item: ScoreItem) -> ScoreItem:
    return replace(
        item,
        parent_path_raw=tuple(item.parent_path_raw),
        parent_path_norm=tuple(item.parent_path_norm),
        raw_payload=_deep_freeze(item.raw_payload),
        missing_fields=frozenset(item.missing_fields),
    )


def _freeze_document(document: TemplateDocument) -> TemplateDocument:
    return TemplateDocument(
        source=document.source,
        display_name=document.display_name,
        search_name=document.search_name,
        template_type=document.template_type,
        items=tuple(_freeze_score_item(item) for item in document.items),
        raw_rows=tuple(_deep_freeze(row) for row in document.raw_rows),
        errors=_deep_freeze(tuple(document.errors)),
    )


def _contains_sensitive_detail(detail: str) -> bool:
    folded = detail.casefold()
    sensitive_markers = (
        'token', 'cookie', 'authorization', 'header', 'jsessionid',
        'x-api-key', 'x_api_key', 'apikey', 'bearer',
    )
    return (
        any(marker in folded for marker in sensitive_markers)
        or re.search(r'(?<!\w)[\w.-]+\s*=\s*\S+', detail) is not None
    )


def _sanitize_error_string(detail: str) -> str:
    normalized = detail.replace('\r', ' ').replace('\n', ' ').strip()
    if _contains_sensitive_detail(normalized):
        return '<sensitive details omitted>'
    return normalized[:300]


def safe_error_text(exc: BaseException) -> str:
    """Return useful scalar context without serializing attached HTTP objects."""

    prefix = type(exc).__name__
    omitted_types = tuple(
        f'<omitted:{type(value).__name__}>'
        for value in exc.args
        if not isinstance(value, (str, bool, int, float, type(None)))
    )
    if len(exc.args) != 1:
        suffix = f" ({', '.join(omitted_types)})" if omitted_types else ''
        return f'{prefix}: <sensitive details omitted>{suffix}'[:300]

    value = exc.args[0]
    if not isinstance(value, (str, bool, int, float, type(None))):
        return f'{prefix}: {omitted_types[0]}'[:300]
    detail = str(value).replace('\r', ' ').replace('\n', ' ').strip()
    detail = _sanitize_error_string(detail)
    return (f'{prefix}: {detail}' if detail else prefix)[:300]


def _publish_comparison_progress(
    output_dir: Path,
    summary_rows: Sequence[Mapping[str, Any]],
    errors: Sequence[str],
    web_reports: Sequence[Mapping[str, Any]],
    completed: int,
    total: int,
) -> None:
    observer = _comparison_progress_observer.get()
    if observer is not None:
        try:
            observer(ComparisonRunProgress(
                ComparisonRunResult(
                    output_dir,
                    tuple(summary_rows),
                    tuple(errors),
                    tuple(web_reports),
                ),
                completed,
                total,
            ))
        except Exception:
            # UI observers are best-effort and must not affect business work.
            pass


def _incomplete_row(
    selection: CandidateSelection,
    local: TemplateDocument | None,
    meta: RemoteTemplateMeta | None,
    error: str,
) -> dict[str, Any]:
    return {
        '本地文件': selection.local_source,
        '搜索名称': '' if local is None else local.search_name,
        '网站模板名称': '' if meta is None else meta.name,
        '版本': '' if meta is None else meta.version,
        '模板ID': selection.template_id,
        '类型': '' if meta is None else meta.template_type.value,
        '分类': '' if meta is None else meta.category,
        '名称相似度': '',
        '本地打分项数': '' if local is None else len(local.items),
        '网站打分项数': '',
        '完全一致项数': 0,
        '差异项数': 0,
        '机器结论': '数据不完整',
        '对比报告': '',
        '错误信息': error,
    }


_DIFFERENCE_LABELS = {
    'LOCAL_ONLY': '仅本地存在',
    'REMOTE_ONLY': '仅网站存在',
    'PATH_CHANGED': '所属要素不同',
    'DESCRIPTION_CHANGED': '评分文字不同',
    'ORDER_CHANGED': '顺序不同',
    'UNMAPPABLE': '数据无法映射',
}
_FIELD_LABELS = {
    'item': '评分项',
    'order': '序号',
    'position': '位置',
    'parent_path': '所属要素',
    'description': '评分文字',
    'completeness': '数据完整性',
}


def _web_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (tuple, list)):
        return ' > '.join(_web_text(part) for part in value)
    if isinstance(value, Mapping):
        return '；'.join(f'{key}: {_web_text(nested)}' for key, nested in value.items())
    return str(value)


def _plain_web_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_web_value(nested) for key, nested in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_web_value(nested) for nested in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def _web_comparison_report(
    local: TemplateDocument,
    meta: RemoteTemplateMeta,
    result: ComparisonResult,
    report_path: Path,
    run_dir: Path,
) -> dict[str, Any]:
    return {
        'local_filename': local.display_name,
        'website_name': meta.name,
        'version': meta.version,
        'template_id': meta.template_id,
        'status': result.status.value,
        'local_count': len(result.local.items),
        'remote_count': len(result.remote.items),
        'exact_count': result.exact_count,
        'difference_count': len(result.differences),
        'report_path': str(report_path.relative_to(run_dir)),
        'differences': [
            {
                'kind': difference.kind,
                'kind_label': _DIFFERENCE_LABELS.get(
                    difference.kind, difference.kind
                ),
                'local_order': difference.local_order,
                'remote_order': difference.remote_order,
                'field_label': _FIELD_LABELS.get(
                    difference.field, difference.field
                ),
                'local_value': _web_text(difference.local_value),
                'remote_value': _web_text(difference.remote_value),
            }
            for difference in result.differences
        ],
    }


def _local_components(
    documents: Mapping[str, TemplateDocument],
) -> dict[str, str]:
    """Create stable, case-insensitively unique local output components."""

    components: dict[str, str] = {}
    used: set[str] = set()
    for source, document in documents.items():
        display_name = (
            document.display_name
            if isinstance(document, TemplateDocument)
            else Path(source).name
        )
        preferred = Path(display_name).stem or Path(source).stem
        base = safe_filename(preferred)
        component = base
        if component.casefold() in used:
            digest = hashlib.sha256(source.encode('utf-8')).hexdigest()[:12]
            component = f'{base}__{digest}'
            serial = 2
            while component.casefold() in used:
                component = f'{base}__{digest}_{serial:02d}'
                serial += 1
        components[source] = component
        used.add(component.casefold())
    return components


def _create_run_directory(output_root: Path) -> Path:
    output_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    serial = 1
    while True:
        name = timestamp if serial == 1 else f'{timestamp}_{serial:02d}'
        candidate = output_root / name
        try:
            candidate.mkdir()
        except FileExistsError:
            serial += 1
            continue
        return candidate


def _deduplicate_selections(
    selections: Sequence[CandidateSelection],
) -> tuple[CandidateSelection, ...]:
    unique: list[CandidateSelection] = []
    seen: set[tuple[str, str]] = set()
    for selection in selections:
        normalized = CandidateSelection(
            str(selection.local_source), str(selection.template_id),
        )
        key = (normalized.local_source, normalized.template_id)
        if key not in seen:
            seen.add(key)
            unique.append(normalized)
    return tuple(unique)


class TemplateLookupService:
    def __init__(
        self,
        host: str,
        api: TemplateApi,
        page_size: int = 500,
    ) -> None:
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or page_size < 1
        ):
            raise ValueError('page_size must be a positive integer')
        self._host = host
        self._page_size = page_size
        self._api = api
        self._library_cache: tuple[RemoteTemplateMeta, ...] | None = None
        self._payload_cache: dict[tuple[str, str], RemoteTemplatePayload] = {}

    @property
    def host(self) -> str:
        return self._host

    @property
    def library_loaded(self) -> bool:
        return self._library_cache is not None

    def load_library(self, force: bool = False) -> tuple[RemoteTemplateMeta, ...]:
        if force:
            self._library_cache = None
            self._payload_cache.clear()
        elif self._library_cache is not None:
            return self._library_cache

        loaded: list[RemoteTemplateMeta] = []
        scanned_rows = 0
        seen_template_ids: set[str] = set()
        page_no = 1
        expected_total: int | None = None
        while True:
            page = self._api.list_templates(self._page_size, page_no)
            rows, total = self._validate_page((page.rows, page.total), page_no)
            if expected_total is None:
                expected_total = total
            elif total != expected_total:
                raise IncompleteLibraryError(
                    f'Template library total changed on page {page_no}'
                )

            if not rows and scanned_rows < total:
                raise IncompleteLibraryError(
                    f'Template library ended early on page {page_no}'
                )

            try:
                for row in rows:
                    if not isinstance(row, Mapping):
                        raise TypeError('metadata row is not a mapping')
                    scanned_rows += 1
                    sanitized_row = sanitize_remote_payload(row)
                    if str(sanitized_row.get('useFlag', '')) != _ENABLED_TEMPLATE_USE_FLAG:
                        continue
                    meta = _freeze_meta(remote_meta_from_api(sanitized_row))
                    if meta.template_id in seen_template_ids:
                        raise ValueError(
                            f'duplicate template ID {meta.template_id}'
                        )
                    seen_template_ids.add(meta.template_id)
                    loaded.append(meta)
            except (TypeError, ValueError) as exc:
                raise IncompleteLibraryError(
                    f'Malformed template metadata on page {page_no}'
                ) from exc

            if scanned_rows > total:
                raise IncompleteLibraryError(
                    f'Template library exceeded reported total on page {page_no}'
                )
            if scanned_rows == total:
                completed = tuple(loaded)
                self._library_cache = completed
                return completed
            page_no += 1

    def load_payload(self, meta: RemoteTemplateMeta) -> RemoteTemplatePayload:
        current_meta = _freeze_meta(meta)
        cache_key = (self._host, str(current_meta.template_id))
        cached = self._payload_cache.get(cache_key)
        if cached is not None:
            if _meta_identity(cached.meta) == _meta_identity(current_meta):
                return cached
            self._payload_cache.pop(cache_key, None)

        template_id = str(current_meta.template_id)
        tree_response = self._api.get_template_tree(template_id)
        detail = self._api.get_template_detail(template_id)
        detail_response = (detail.grid, detail.columns)
        raw = _deep_freeze(sanitize_remote_payload({
            'tree': tree_response,
            'detail': detail_response,
        }))
        tree_rows = self._as_sequence(raw['tree'], 'tree response')
        detail_parts = self._as_sequence(raw['detail'], 'detail response')
        if len(detail_parts) != 2:
            raise ValueError('detail response must contain data grid and columns')
        detail_grid = self._as_sequence(detail_parts[0], 'detail data grid')
        detail_columns = self._as_sequence(detail_parts[1], 'detail columns')

        payload = RemoteTemplatePayload(
            meta=current_meta,
            tree_rows=tree_rows,
            detail_grid=detail_grid,
            detail_columns=detail_columns,
            raw=raw,
        )
        self._payload_cache[cache_key] = payload
        return payload

    def prefetch_payloads(self, template_ids: Sequence[str]) -> None:
        self._api.prefetch_payloads(
            tuple(dict.fromkeys(str(value) for value in template_ids))
        )

    def export_selected_templates(
        self,
        *,
        selections: Sequence[CandidateSelection],
        candidate_index: Mapping[str, RemoteTemplateMeta],
        output_root: Path,
    ) -> TemplateExportResult:
        """Download each distinct selected website template as one elements workbook."""

        run_dir = _create_run_directory(Path(output_root))
        files: list[Path] = []
        errors: list[str] = []
        template_ids: list[str] = []
        seen: set[str] = set()
        for selection in selections:
            template_id = str(selection.template_id)
            if template_id not in seen:
                seen.add(template_id)
                template_ids.append(template_id)

        self.prefetch_payloads(
            tuple(
                template_id
                for template_id in template_ids
                if isinstance(candidate_index.get(template_id), RemoteTemplateMeta)
            )
        )

        for template_id in template_ids:
            meta = candidate_index.get(template_id)
            if not isinstance(meta, RemoteTemplateMeta):
                errors.append(f'{template_id}：找不到候选模板元数据')
                continue
            try:
                payload = self.load_payload(meta)
                base_name = safe_filename(
                    f'{meta.name}_v{meta.version}_{meta.template_id}_评审要素'
                )
                target = run_dir / f'{base_name}.xlsx'
                files.append(write_template_elements(payload, target))
            except Exception as exc:
                errors.append(f'{meta.name}：{safe_error_text(exc)}')

        return TemplateExportResult(run_dir, tuple(files), tuple(errors))

    def compare_selected(
        self,
        *,
        selections: Sequence[CandidateSelection],
        local_documents: Mapping[str, TemplateDocument],
        candidate_index: Mapping[str, RemoteTemplateMeta],
        output_root: Path,
    ) -> ComparisonRunResult:
        """Download and compare only explicitly selected local/remote pairs."""

        snapshot = ComparisonRunRequest(
            host=self._host,
            documents=local_documents,
            selections=tuple(selections),
            candidate_index=candidate_index,
            output_root=output_root,
        )
        run_dir = _create_run_directory(snapshot.output_root)
        summary_path = run_dir / '查重汇总.xlsx'
        summary_rows: list[Mapping[str, Any]] = []
        web_reports: list[Mapping[str, Any]] = []
        errors: list[str] = []
        components = _local_components(snapshot.documents)
        local_export_errors: dict[str, str] = {}

        def write_checkpoint() -> None:
            try:
                write_summary(tuple(summary_rows), summary_path)
            except Exception as exc:
                errors.append(
                    f'查重汇总写入失败：{safe_error_text(exc)}'
                )

        for local_source, document in snapshot.documents.items():
            if not isinstance(document, TemplateDocument):
                local_export_errors[local_source] = '本地模板数据无效'
                errors.append(f'{local_source}: 本地模板数据无效')
                continue
            if not _document_source_matches(local_source, document):
                error = '本地映射键与模板来源不一致'
                local_export_errors[local_source] = error
                errors.append(f'{local_source}: {error}')
                continue
            try:
                write_local_standardized(
                    document,
                    run_dir / '本地标准化' / f'{components[local_source]}.xlsx',
                )
            except Exception as exc:
                error = f'本地标准化写入失败：{safe_error_text(exc)}'
                local_export_errors[local_source] = error
                errors.append(f'{local_source}: {error}')

        unique_selections = _deduplicate_selections(snapshot.selections)
        self.prefetch_payloads(
            tuple(
                selection.template_id
                for selection in unique_selections
                if isinstance(
                    snapshot.candidate_index.get(selection.template_id),
                    RemoteTemplateMeta,
                )
            )
        )
        total_selections = len(unique_selections)
        for completed, selection in enumerate(unique_selections, start=1):
            local = snapshot.documents.get(selection.local_source)
            meta = snapshot.candidate_index.get(selection.template_id)
            validation_errors: list[str] = []
            if not isinstance(local, TemplateDocument):
                local = None
                validation_errors.append('找不到本地模板')
            elif selection.local_source in local_export_errors:
                validation_errors.append(local_export_errors[selection.local_source])
            if not isinstance(meta, RemoteTemplateMeta):
                meta = None
                validation_errors.append('找不到候选模板元数据')
            elif str(meta.template_id) != selection.template_id:
                validation_errors.append('候选模板ID与索引不一致')

            if validation_errors:
                error = '；'.join(validation_errors)
                summary_rows.append(_incomplete_row(selection, local, meta, error))
                errors.append(
                    f'{selection.local_source} / {selection.template_id}: {error}'
                )
                write_checkpoint()
                _publish_comparison_progress(
                    run_dir,
                    summary_rows,
                    errors,
                    web_reports,
                    completed,
                    total_selections,
                )
                continue

            try:
                payload = self.load_payload(meta)
                if _meta_identity(payload.meta) != _meta_identity(meta):
                    raise ValueError('下载详情的模板元数据与所选候选不一致')
                remote = remote_payload_to_document(payload)
                result = compare_templates(local, remote)
                report_paths = write_candidate_reports(
                    local,
                    payload,
                    result,
                    run_dir / '候选模板' / components[selection.local_source],
                )
                summary_rows.append({
                    '本地文件': selection.local_source,
                    '搜索名称': local.search_name,
                    '网站模板名称': meta.name,
                    '版本': meta.version,
                    '模板ID': meta.template_id,
                    '类型': meta.template_type.value,
                    '分类': meta.category,
                    '名称相似度': '',
                    '本地打分项数': len(result.local.items),
                    '网站打分项数': len(result.remote.items),
                    '完全一致项数': result.exact_count,
                    '差异项数': len(result.differences),
                    '机器结论': result.status.value,
                    '对比报告': str(
                        report_paths.comparison_workbook.relative_to(run_dir)
                    ),
                    '错误信息': '',
                })
                web_reports.append(_web_comparison_report(
                    local,
                    meta,
                    result,
                    report_paths.comparison_workbook,
                    run_dir,
                ))
            except Exception as exc:
                error = safe_error_text(exc)
                summary_rows.append(_incomplete_row(selection, local, meta, error))
                errors.append(
                    f'{selection.local_source} / {selection.template_id}: {error}'
                )
            write_checkpoint()
            _publish_comparison_progress(
                run_dir,
                summary_rows,
                errors,
                web_reports,
                completed,
                total_selections,
            )

        if not unique_selections:
            write_checkpoint()
        return ComparisonRunResult(
            output_dir=run_dir,
            summary_rows=tuple(summary_rows),
            errors=tuple(errors),
            web_reports=tuple(web_reports),
        )

    @staticmethod
    def _validate_page(response: Any, page_no: int) -> tuple[Sequence[Any], int]:
        if (
            not isinstance(response, (list, tuple))
            or len(response) != 2
        ):
            raise IncompleteLibraryError(
                f'Malformed template library response on page {page_no}'
            )
        rows, raw_total = response
        if (
            not isinstance(rows, Sequence)
            or isinstance(rows, (str, bytes, bytearray))
        ):
            raise IncompleteLibraryError(
                f'Malformed template rows on page {page_no}'
            )
        if isinstance(raw_total, bool):
            raise IncompleteLibraryError(
                f'Malformed template total on page {page_no}'
            )
        try:
            total = int(raw_total)
        except (TypeError, ValueError, OverflowError) as exc:
            raise IncompleteLibraryError(
                f'Malformed template total on page {page_no}'
            ) from exc
        if total < 0 or str(total) != str(raw_total).strip():
            raise IncompleteLibraryError(
                f'Malformed template total on page {page_no}'
            )
        return rows, total

    @staticmethod
    def _as_sequence(value: Any, label: str) -> Sequence[Any]:
        if (
            not isinstance(value, Sequence)
            or isinstance(value, (str, bytes, bytearray))
        ):
            raise ValueError(f'{label} must be a sequence')
        return value


@dataclass
class TaskWorkspace:
    host: str
    environment: str
    execution_node: str
    activity: str = "等待处理"
    upload_paths: tuple[Path, ...] = ()
    documents: dict[str, TemplateDocument] = field(default_factory=dict)
    candidate_index: dict[str, RemoteTemplateMeta] = field(default_factory=dict)
    candidate_rows: list[dict[str, Any]] = field(default_factory=list)
    selection_index: dict[str, CandidateSelection] = field(default_factory=dict)
    lookup: TemplateLookupService | None = None
    pending_action: str = ""
    pending_params: dict[str, Any] = field(default_factory=dict)


class TemplateDedupApplication:
    """In-process application facade used by the first Web prototype."""

    def __init__(
        self,
        *,
        repository: SQLiteTaskRepository,
        artifacts: ArtifactStore,
        template_api_factory: Callable[[str, str, str], TemplateApi],
    ) -> None:
        self.repository = repository
        self.artifacts = artifacts
        self.template_api_factory = template_api_factory
        self._workspaces: dict[str, TaskWorkspace] = {}

    def create_workspace(
        self,
        task_id: str,
        *,
        host: str,
        environment: str,
        execution_node: str,
        upload_paths: Sequence[Path],
    ) -> TaskWorkspace:
        workspace = TaskWorkspace(
            host=host.rstrip("/"),
            environment=environment,
            execution_node=execution_node,
            upload_paths=tuple(Path(path) for path in upload_paths),
        )
        self._workspaces[task_id] = workspace
        return workspace

    def workspace(self, task_id: str) -> TaskWorkspace:
        try:
            return self._workspaces[task_id]
        except KeyError as exc:
            raise RuntimeError("任务运行状态已丢失，请重新上传模板") from exc

    def _lookup(self, workspace: TaskWorkspace) -> TemplateLookupService:
        if workspace.lookup is not None:
            return workspace.lookup
        api = self.template_api_factory(
            workspace.host,
            workspace.environment,
            workspace.execution_node,
        )
        workspace.lookup = TemplateLookupService(workspace.host, api)
        return workspace.lookup

    def parse_uploads(self, task_id: str) -> Mapping[str, Any]:
        workspace = self.workspace(task_id)
        workspace.activity = "正在解析本地 Word 模板"
        documents: dict[str, TemplateDocument] = {}
        errors: list[str] = []
        for path in workspace.upload_paths:
            try:
                document = parse_local_template(path)
                documents[document.source] = document
            except Exception as exc:
                errors.append(f"{path.name}：{safe_error_text(exc)}")
        if not documents:
            raise ValueError("没有成功解析的 Word 模板")
        workspace.documents = documents
        workspace.activity = "处理完成"
        return {
            "stage": "parsed",
            "files": [
                {
                    "source": source,
                    "filename": document.display_name,
                    "search_name": document.search_name,
                    "template_type": document.template_type.value,
                    "item_count": len(document.items),
                }
                for source, document in documents.items()
            ],
            "errors": errors,
        }

    def search(
        self,
        task_id: str,
        *,
        mode: str,
        query: str,
        force_refresh: bool = False,
    ) -> Mapping[str, Any]:
        workspace = self.workspace(task_id)
        if not workspace.documents:
            raise RuntimeError("请先解析本地 Word 模板")
        if force_refresh:
            workspace.lookup = None
        workspace.activity = "正在通过所选设备读取已启用模板"
        lookup = self._lookup(workspace)
        library = lookup.load_library()
        rows: list[dict[str, Any]] = []
        candidate_index: dict[str, RemoteTemplateMeta] = {}
        selection_index: dict[str, CandidateSelection] = {}
        normalized_query = query.strip()
        for source, document in workspace.documents.items():
            if mode == "code":
                if not normalized_query:
                    raise ValueError("请输入模板编码")
                matches = rank_candidates_by_code(
                    document, library, normalized_query, limit=20
                )
            elif mode == "name":
                ranked_document = (
                    replace(document, search_name=normalized_query)
                    if normalized_query
                    else document
                )
                matches = rank_candidates(ranked_document, library, limit=20)
            else:
                raise ValueError("搜索方式无效")
            for match in matches:
                meta = match.remote
                candidate_index[meta.template_id] = meta
                key = hashlib.sha256(
                    f"{source}\0{meta.template_id}".encode("utf-8")
                ).hexdigest()[:20]
                selection_index[key] = CandidateSelection(source, meta.template_id)
                rows.append(
                    {
                        "selection_key": key,
                        "local_source": source,
                        "local_filename": document.display_name,
                        "template_id": meta.template_id,
                        "name": meta.name,
                        "version": meta.version,
                        "template_type": meta.template_type.value,
                        "category": meta.category,
                        "similarity": round(match.similarity, 2),
                        "reason": match.reason,
                    }
                )
        workspace.candidate_index = candidate_index
        workspace.candidate_rows = rows
        workspace.selection_index = selection_index
        workspace.activity = "处理完成"
        return {"stage": "candidates", "rows": rows, "count": len(rows)}

    def compare(self, task_id: str, selection_keys: Sequence[str]) -> Mapping[str, Any]:
        workspace = self.workspace(task_id)
        lookup = self._lookup(workspace)
        selections = self._resolve_selections(workspace, selection_keys)
        workspace.activity = "正在通过所选设备下载候选模板"
        lookup.prefetch_payloads(
            tuple(selection.template_id for selection in selections)
        )
        workspace.activity = "正在 Mac mini 生成对比报告"
        output_root = self.artifacts.output_directory(task_id) / "comparison"
        result = lookup.compare_selected(
            selections=selections,
            local_documents=workspace.documents,
            candidate_index=workspace.candidate_index,
            output_root=output_root,
        )
        registered = self._register_outputs(
            task_id,
            result.output_dir,
            result.errors,
            web_reports=result.web_reports,
        )
        workspace.activity = "处理完成"
        return registered

    def export_elements(
        self, task_id: str, selection_keys: Sequence[str]
    ) -> Mapping[str, Any]:
        workspace = self.workspace(task_id)
        lookup = self._lookup(workspace)
        selections = self._resolve_selections(workspace, selection_keys)
        workspace.activity = "正在通过所选设备下载评审要素"
        lookup.prefetch_payloads(
            tuple(selection.template_id for selection in selections)
        )
        output_root = self.artifacts.output_directory(task_id) / "elements"
        result = lookup.export_selected_templates(
            selections=selections,
            candidate_index=workspace.candidate_index,
            output_root=output_root,
        )
        registered = self._register_outputs(task_id, result.output_dir, result.errors)
        workspace.activity = "处理完成"
        return registered

    @staticmethod
    def _resolve_selections(
        workspace: TaskWorkspace, selection_keys: Sequence[str]
    ) -> tuple[CandidateSelection, ...]:
        selections = tuple(
            workspace.selection_index[key]
            for key in dict.fromkeys(selection_keys)
            if key in workspace.selection_index
        )
        if not selections:
            raise ValueError("请至少选择一个候选模板")
        return selections

    def _register_outputs(
        self,
        task_id: str,
        output_dir: Path,
        errors: Sequence[str],
        *,
        web_reports: Sequence[Mapping[str, Any]] = (),
    ) -> Mapping[str, Any]:
        files = tuple(path for path in output_dir.rglob("*") if path.is_file())
        artifact_ids: list[str] = []
        artifacts_by_path: dict[str, str] = {}
        for path in files:
            media_type = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                if path.suffix.lower() == ".xlsx"
                else "application/json"
            )
            artifact_id = self.repository.register_artifact(
                task_id=task_id,
                filename=path.name,
                path=path,
                media_type=media_type,
            )
            artifact_ids.append(artifact_id)
            artifacts_by_path[str(path.relative_to(output_dir))] = artifact_id
        zip_path = self.artifacts.make_zip(task_id, files)
        zip_id = self.repository.register_artifact(
            task_id=task_id,
            filename=zip_path.name,
            path=zip_path,
            media_type="application/zip",
        )
        rendered_reports: list[dict[str, Any]] = []
        for frozen_report in web_reports:
            report = _plain_web_value(frozen_report)
            report_path = str(report.pop('report_path', ''))
            report['artifact_id'] = artifacts_by_path.get(report_path, '')
            rendered_reports.append(report)
        return {
            "stage": "complete",
            "artifact_ids": artifact_ids,
            "zip_artifact_id": zip_id,
            "errors": list(errors),
            "web_reports": rendered_reports,
        }
