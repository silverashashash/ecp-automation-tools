"""Template comparison core migrated from Mac legacy commit 558aaa00.

This module contains no GUI or website transport code. Numeric score fields are
retained for human review, while equality is based on hierarchy, text and order.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Sequence

import openpyxl

from .word_parser import build_tree_rows, parse_docx


class TemplateType(str, Enum):
    TECHNICAL = '技术详评'
    BUSINESS = '商务详评'
    ALL = '全部'


class ComparisonStatus(str, Enum):
    EXACT = '完全一致'
    DIFFERENT = '存在差异'
    INCOMPLETE = '数据不完整'


@dataclass(frozen=True)
class ScoreItem:
    order: int
    parent_path_raw: tuple[str, ...]
    parent_path_norm: tuple[str, ...]
    description_raw: str
    description_norm: str
    minus_flag: bool | None = None
    editable_default_flag: bool | None = None
    default_score: Decimal | None = None
    highest_score: Decimal | None = None
    lowest_score: Decimal | None = None
    score_type: str = ''
    level_difference: Decimal | None = None
    score_sequence: str = ''
    ai_score_type: str = ''
    source_ref: str = ''
    raw_payload: Mapping[str, Any] = field(default_factory=dict, compare=False)
    missing_fields: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def from_values(
        cls,
        *,
        order: int,
        parent_path: Sequence[str],
        description: Any,
        source_ref: str,
        **values: Any,
    ) -> ScoreItem:
        raw_payload = {
            key: value
            for key, value in values.items()
            if key not in {'raw_payload', 'missing_fields'}
        }
        raw_payload.update(values.get('raw_payload') or {})
        return cls(
            order=order,
            parent_path_raw=tuple(str(x) if x is not None else '' for x in parent_path),
            parent_path_norm=tuple(normalize_text(x, title=True) for x in parent_path),
            description_raw=str(description) if description is not None else '',
            description_norm=normalize_text(description),
            source_ref=source_ref,
            highest_score=normalize_decimal(values.get('highest_score')),
            lowest_score=normalize_decimal(values.get('lowest_score')),
            default_score=normalize_decimal(values.get('default_score')),
            level_difference=normalize_decimal(values.get('level_difference')),
            minus_flag=normalize_bool(values.get('minus_flag')),
            editable_default_flag=normalize_bool(values.get('editable_default_flag')),
            score_type=normalize_text(values.get('score_type')),
            score_sequence=normalize_text(values.get('score_sequence')),
            ai_score_type=normalize_text(values.get('ai_score_type')),
            raw_payload=raw_payload,
            missing_fields=frozenset(values.get('missing_fields') or ()),
        )


@dataclass(frozen=True)
class TemplateDocument:
    source: str
    display_name: str
    search_name: str
    template_type: TemplateType
    items: tuple[ScoreItem, ...]
    raw_rows: tuple[Mapping[str, Any], ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class RemoteTemplateMeta:
    template_id: str
    name: str
    version: str
    template_type: TemplateType
    category: str
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False)

    @property
    def template_code(self) -> str:
        value = self.raw.get('tmplCode')
        return '' if value is None else str(value)


@dataclass(frozen=True)
class RemoteTemplatePayload:
    meta: RemoteTemplateMeta
    tree_rows: tuple[Mapping[str, Any], ...]
    detail_grid: Sequence[Mapping[str, Any]]
    detail_columns: Sequence[Any]
    raw: Mapping[str, Any]


@dataclass(frozen=True)
class CandidateMatch:
    local_source: str
    remote: RemoteTemplateMeta
    similarity: float
    reason: str


@dataclass(frozen=True)
class Difference:
    kind: str
    local_order: int | None
    remote_order: int | None
    field: str
    local_value: Any
    remote_value: Any


@dataclass(frozen=True)
class ComparisonResult:
    status: ComparisonStatus
    local: TemplateDocument
    remote: TemplateDocument
    differences: tuple[Difference, ...]
    exact_count: int


_DASHES = str.maketrans({'～': '-', '~': '-', '—': '-', '–': '-', '−': '-'})
_PUNCTUATION_EQUIVALENTS = str.maketrans({
    '。': '.',
    '、': ',',
    '；': ';',
    '：': ':',
    '！': '!',
    '？': '?',
    '（': '(',
    '）': ')',
    '【': '[',
    '】': ']',
    '〔': '[',
    '〕': ']',
    '“': '"',
    '”': '"',
    '‘': "'",
    '’': "'",
    '《': '<',
    '》': '>',
    '〈': '<',
    '〉': '>',
    '…': '...',
})
_FORBIDDEN = re.compile(r'[<>:"/\\|?*]')
LOCAL_COLUMNS = ['层级', '要素名称', '评分细则', '扣分项', '可改默认分',
                 '默认分', '要素分类', '分数类型', '最高分', '最低分',
                 '级差', '分数序列', 'AI分数类型']
NAME_SUFFIXES = ('技术详评细则', '技术评审细则', '商务详评细则',
                 '商务评审细则', '详评模板', '评审标准')
_SCORE_FIELD_COLUMNS = {
    '扣分项': 'minus_flag',
    '可改默认分': 'editable_default_flag',
    '默认分': 'default_score',
    '分数类型': 'score_type',
    '最高分': 'highest_score',
    '最低分': 'lowest_score',
    '级差': 'level_difference',
    '分数序列': 'score_sequence',
    'AI分数类型': 'ai_score_type',
}
_BASE_CRITICAL_FIELDS = frozenset({
    'description',
    'parent_path',
})
_BASE_SCORE_COMPARE_FIELDS = (
    'default_score',
    'highest_score',
    'lowest_score',
)
_CONDITIONAL_SCORE_FIELDS = {
    '级差': 'level_difference',
    '分数序列': 'score_sequence',
}
_FLAG_TYPE_COMPARE_FIELDS = (
    'minus_flag',
    'editable_default_flag',
    'score_type',
    'ai_score_type',
)
REMOTE_ALIASES = {
    'id': ('evabidTmplItemId', 'id'),
    'parent_id': ('parItemId', 'parentId'),
    'description': ('itemName', 'name'),
    'score_factor': ('scoreFactorFlag', 'scoreFactor'),
    'minus_flag': ('minusFlag',),
    'editable_default_flag': ('updDftScoreFlag',),
    'default_score': ('dftScore',),
    'highest_score': ('highestScore',),
    'lowest_score': ('lowestScore',),
    'score_type': ('scoreType',),
    'level_difference': ('levDifScore',),
    'score_sequence': ('scoreSn',),
    'ai_score_type': ('aiScoreType',),
}
_REMOTE_SCORE_TYPE_CODES = {
    '130100001': '级差',
    '130100002': '分数序列',
}
_REMOTE_AI_SCORE_TYPE_CODES = {
    '240014001': '主观分',
}
_REMOTE_DETAIL_COLUMNS = {
    'highest_score': '最高分',
    'lowest_score': '最低分',
    'level_difference': '级差',
}
_REMOTE_CREDENTIAL_KEYS = frozenset({
    'token', 'cookie', 'headers', 'authorization', 'jsessionid', 'dd', 'tokenid',
})


def normalize_text(value: Any, *, title: bool = False) -> str:
    text = unicodedata.normalize(
        'NFKC', str(value) if value is not None else ''
    ).translate(_DASHES).translate(_PUNCTUATION_EQUIVALENTS)
    text = re.sub(r'\s+', '', text)
    if title:
        text = re.sub(r'[，。；：、,.…!！?？]+$', '', text)
    return text


def normalize_decimal(value: Any) -> Decimal | None:
    text = normalize_text(value)
    if not text:
        return None
    try:
        return Decimal(text).normalize()
    except InvalidOperation:
        return None


def normalize_bool(value: Any) -> bool | None:
    text = normalize_text(value).lower()
    if text in {'是', 'true', '1', '100038002'}:
        return True
    if text in {'否', 'false', '0', '100038001'}:
        return False
    return None


def safe_filename(value: Any) -> str:
    cleaned = _FORBIDDEN.sub('_', str(value or '')).strip().rstrip('.')
    return cleaned or '未命名模板'


def discover_input_files(path: Path) -> list[Path]:
    path = Path(path)
    candidates = [path] if path.is_file() else list(path.rglob('*'))
    return sorted(
        (candidate for candidate in candidates
         if candidate.is_file() and candidate.suffix.lower() in {'.docx', '.xlsx'}
         and not candidate.name.startswith('~$')),
        key=lambda candidate: str(candidate).casefold(),
    )


def derive_search_name(path: Path) -> str:
    name = Path(path).stem.lstrip('-').strip()
    changed = True
    while changed:
        changed = False
        for suffix in NAME_SUFFIXES:
            if name.endswith(suffix):
                name = name[:-len(suffix)].strip(' _-')
                changed = True
    return name or Path(path).stem


def infer_template_type(name: str) -> TemplateType:
    normalized = normalize_text(name)
    if '技术' in normalized:
        return TemplateType.TECHNICAL
    if '商务' in normalized:
        return TemplateType.BUSINESS
    return TemplateType.ALL


def remote_meta_from_api(row: Mapping[str, Any]) -> RemoteTemplateMeta:
    template_id = row.get('evabidTmplId')
    name = row.get('tmplName')
    if template_id is None or normalize_text(template_id) == '':
        raise ValueError('Remote template metadata is missing evabidTmplId')
    if name is None or normalize_text(name) == '':
        raise ValueError('Remote template metadata is missing tmplName')

    type_code = normalize_text(row.get('evabidTmplType'))
    template_type = {
        '130117003': TemplateType.BUSINESS,
        '130117004': TemplateType.TECHNICAL,
    }.get(type_code, TemplateType.ALL)
    version = row.get('ver')
    category = row.get('evabidTmplMatCat')
    return RemoteTemplateMeta(
        template_id=str(template_id),
        name=str(name),
        version='' if version is None else str(version),
        template_type=template_type,
        category='' if category is None else str(category),
        raw=row,
    )


def sanitize_remote_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    active_containers: set[int] = set()

    def sanitize(value: Any) -> Any:
        if isinstance(value, Mapping):
            container_id = id(value)
            if container_id in active_containers:
                return '<cyclic-reference>'
            active_containers.add(container_id)
            try:
                return {
                    key: sanitize(nested)
                    for key, nested in value.items()
                    if normalize_text(key).casefold() not in _REMOTE_CREDENTIAL_KEYS
                }
            finally:
                active_containers.remove(container_id)
        if isinstance(value, (list, tuple, set, frozenset)):
            container_id = id(value)
            if container_id in active_containers:
                return '<cyclic-reference>'
            active_containers.add(container_id)
            try:
                values = (sanitize(nested) for nested in value)
                if isinstance(value, list):
                    return list(values)
                if isinstance(value, tuple):
                    return tuple(values)
                return type(value)(values)
            finally:
                active_containers.remove(container_id)
        return value

    return sanitize(payload)


def _remote_alias_value(row: Mapping[str, Any], field_name: str) -> Any:
    for alias in REMOTE_ALIASES[field_name]:
        if alias in row:
            return row[alias]
    return None


def _remote_node_id(value: Any) -> str:
    return normalize_text(value)


def _remote_is_root(row: Mapping[str, Any]) -> bool:
    return normalize_bool(row.get('root')) is True


def _remote_parent_path(
    row: Mapping[str, Any],
    nodes: Mapping[str, Mapping[str, Any]],
) -> tuple[tuple[str, ...], bool]:
    parent_id = _remote_node_id(_remote_alias_value(row, 'parent_id'))
    if not parent_id:
        return (), False

    reverse_path: list[str] = []
    visited: set[str] = set()
    while parent_id:
        if parent_id in visited:
            return tuple(reversed(reverse_path)), False
        visited.add(parent_id)
        parent = nodes.get(parent_id)
        if parent is None:
            return tuple(reversed(reverse_path)), False
        if _remote_is_root(parent):
            return tuple(reversed(reverse_path)), bool(reverse_path)
        title = _remote_alias_value(parent, 'description')
        if not normalize_text(title, title=True):
            return tuple(reversed(reverse_path)), False
        reverse_path.append(str(title))
        parent_id = _remote_node_id(_remote_alias_value(parent, 'parent_id'))

    return tuple(reversed(reverse_path)), bool(reverse_path)


def _remote_detail_match(
    detail_grid: Sequence[Mapping[str, Any]],
    parent_path: Sequence[str],
    description: Any,
) -> Mapping[str, Any] | None:
    if not parent_path or not normalize_text(description):
        return None
    expected_parent = normalize_text(parent_path[-1], title=True)
    expected_description = normalize_text(description)
    matches = [
        detail_row
        for detail_row in detail_grid
        if normalize_text(detail_row.get('父级'), title=True) == expected_parent
        and normalize_text(detail_row.get('评分项')) == expected_description
    ]
    if len(matches) == 1:
        return matches[0]

    numbered_matches = [
        detail_row
        for _order, detail_path, detail_description, detail_row
        in _remote_numbered_detail_entries(detail_grid)
        if detail_path == tuple(
            normalize_text(value, title=True) for value in parent_path
        )
        and detail_description == normalize_text(description)
    ]
    return numbered_matches[0] if len(numbered_matches) == 1 else None


def _remote_numbered_detail_entries(
    detail_grid: Sequence[Mapping[str, Any]],
) -> list[tuple[int, tuple[str, ...], str, Mapping[str, Any]]]:
    """Read the website's ordered column0/column1/... display grid."""

    inherited: dict[int, str] = {}
    entries: list[tuple[int, tuple[str, ...], str, Mapping[str, Any]]] = []
    for order, row in enumerate(detail_grid):
        numbered = sorted(
            (
                (int(match.group(1)), value)
                for key, value in row.items()
                if (match := re.fullmatch(r'column(\d+)', str(key)))
            ),
            key=lambda pair: pair[0],
        )
        if not numbered:
            continue
        leaf_column, description = numbered[-1]
        for column, value in numbered[:-1]:
            normalized = normalize_text(value, title=True)
            if not normalized:
                continue
            for deeper in tuple(inherited):
                if deeper > column:
                    inherited.pop(deeper, None)
            inherited[column] = normalized
        description_norm = normalize_text(description)
        if not description_norm:
            continue
        parent_path = tuple(
            inherited[column]
            for column in sorted(inherited)
            if column < leaf_column
        )
        entries.append((order, parent_path, description_norm, row))
    return entries


def _remote_display_order(
    score_leaves: Sequence[
        tuple[int, Mapping[str, Any], str, Any, tuple[str, ...], bool]
    ],
    detail_grid: Sequence[Mapping[str, Any]],
) -> list[tuple[int, Mapping[str, Any], str, Any, tuple[str, ...], bool]]:
    """Order tree leaves by the same display grid used by the ETP page."""

    entries = _remote_numbered_detail_entries(detail_grid)
    positions_by_key: dict[tuple[tuple[str, ...], str], list[int]] = {}
    positions_by_description: dict[str, list[int]] = {}
    for order, parent_path, description, _row in entries:
        positions_by_key.setdefault((parent_path, description), []).append(order)
        positions_by_description.setdefault(description, []).append(order)

    used_positions: set[int] = set()
    ordered = []
    for original_order, leaf in enumerate(score_leaves):
        _row_number, _row, _node_id, description, parent_path, _complete = leaf
        key = (
            tuple(normalize_text(value, title=True) for value in parent_path),
            normalize_text(description),
        )
        candidates = positions_by_key.get(key, ())
        if not candidates:
            candidates = positions_by_description.get(key[1], ())
        display_order = next(
            (position for position in candidates if position not in used_positions),
            None,
        )
        if display_order is not None:
            used_positions.add(display_order)
        ordered.append((
            display_order is None,
            display_order if display_order is not None else original_order,
            original_order,
            leaf,
        ))
    ordered.sort(key=lambda value: value[:3])
    return [value[3] for value in ordered]


def _remote_detail_key(
    parent_path: Sequence[str],
    description: Any,
) -> tuple[str, str] | None:
    if not parent_path or not normalize_text(description):
        return None
    return (
        normalize_text(parent_path[-1], title=True),
        normalize_text(description),
    )


def _remote_code_value(
    value: Any,
    codes: Mapping[str, str],
) -> tuple[Any, bool]:
    normalized = normalize_text(value)
    if normalized in codes:
        return codes[normalized], True
    if normalized in codes.values():
        return normalized, True
    return value, False


def remote_payload_to_document(payload: RemoteTemplatePayload) -> TemplateDocument:
    tree_rows = tuple(sanitize_remote_payload(row) for row in payload.tree_rows)
    detail_grid = tuple(sanitize_remote_payload(row) for row in payload.detail_grid)
    rows_by_id: dict[str, list[Mapping[str, Any]]] = {}
    errors: list[str] = []
    for row_number, row in enumerate(tree_rows, start=1):
        node_id = _remote_node_id(_remote_alias_value(row, 'id'))
        if not node_id:
            errors.append(f'remote:row:{row_number}:id')
            continue
        rows_by_id.setdefault(node_id, []).append(row)
    duplicate_ids = {
        node_id for node_id, rows in rows_by_id.items() if len(rows) > 1
    }
    errors.extend(f'remote:duplicate_id:{node_id}' for node_id in sorted(duplicate_ids))
    nodes = {
        node_id: rows[0]
        for node_id, rows in rows_by_id.items()
        if len(rows) == 1
    }
    parent_ids = {
        parent_id
        for row in tree_rows
        if (parent_id := _remote_node_id(_remote_alias_value(row, 'parent_id')))
    }
    score_leaves: list[
        tuple[int, Mapping[str, Any], str, Any, tuple[str, ...], bool]
    ] = []

    for row_number, row in enumerate(tree_rows, start=1):
        if _remote_is_root(row):
            continue
        node_id = _remote_node_id(_remote_alias_value(row, 'id'))
        score_factor = normalize_bool(_remote_alias_value(row, 'score_factor'))
        if score_factor is None:
            errors.append(f'remote:{node_id or f"row:{row_number}"}:score_factor')
            continue
        if score_factor is False:
            continue
        if node_id and node_id in parent_ids:
            continue
        description = _remote_alias_value(row, 'description')
        parent_path, path_complete = _remote_parent_path(row, nodes)
        score_leaves.append((
            row_number, row, node_id, description, parent_path, path_complete,
        ))

    score_leaves = _remote_display_order(score_leaves, detail_grid)

    detail_key_counts: dict[tuple[str, str], int] = {}
    for _row_number, _row, _node_id, description, parent_path, path_complete in score_leaves:
        detail_key = (
            _remote_detail_key(parent_path, description) if path_complete else None
        )
        if detail_key is not None:
            detail_key_counts[detail_key] = detail_key_counts.get(detail_key, 0) + 1

    items: list[ScoreItem] = []

    for row_number, row, node_id, description, parent_path, path_complete in score_leaves:
        detail_key = _remote_detail_key(parent_path, description)
        detail_row = (
            _remote_detail_match(detail_grid, parent_path, description)
            if path_complete
            and detail_key is not None
            and detail_key_counts.get(detail_key) == 1
            else None
        )

        values = {
            field_name: _remote_alias_value(row, field_name)
            for field_name in (
                'minus_flag', 'editable_default_flag', 'default_score',
                'highest_score', 'lowest_score', 'score_type',
                'level_difference', 'score_sequence', 'ai_score_type',
            )
        }
        if detail_row is not None:
            for field_name, column in _REMOTE_DETAIL_COLUMNS.items():
                if not normalize_text(values[field_name]):
                    values[field_name] = detail_row.get(column)

        values['score_type'], score_type_valid = _remote_code_value(
            values['score_type'], _REMOTE_SCORE_TYPE_CODES,
        )
        values['ai_score_type'], ai_score_type_valid = _remote_code_value(
            values['ai_score_type'], _REMOTE_AI_SCORE_TYPE_CODES,
        )

        missing_fields: set[str] = set()
        if not normalize_text(description):
            missing_fields.add('description')
        if not path_complete:
            missing_fields.add('parent_path')
        for field_name in ('default_score', 'highest_score', 'lowest_score'):
            if normalize_decimal(values[field_name]) is None:
                missing_fields.add(field_name)
        for field_name in ('minus_flag', 'editable_default_flag'):
            if normalize_bool(values[field_name]) is None:
                missing_fields.add(field_name)
        score_type = normalize_text(values['score_type'])
        if not score_type_valid:
            missing_fields.add('score_type')
        ai_score_type = normalize_text(values['ai_score_type'])
        if not ai_score_type_valid:
            missing_fields.add('ai_score_type')
        if score_type == '级差' and normalize_decimal(values['level_difference']) is None:
            missing_fields.add('level_difference')
        if score_type == '分数序列' and not normalize_text(values['score_sequence']):
            missing_fields.add('score_sequence')

        raw_payload = dict(row)
        if detail_row is not None:
            raw_payload['detail_grid_row'] = detail_row
        items.append(ScoreItem.from_values(
            order=len(items) + 1,
            parent_path=parent_path,
            description=description,
            source_ref=f'remote:{node_id or row_number}',
            raw_payload=raw_payload,
            missing_fields=frozenset(missing_fields),
            **values,
        ))

    return TemplateDocument(
        source=f'remote:{payload.meta.template_id}',
        display_name=payload.meta.name,
        search_name=payload.meta.name,
        template_type=payload.meta.template_type,
        items=tuple(items),
        raw_rows=tree_rows,
        errors=tuple(errors),
    )


def _name_rank(query: str, candidate: str) -> tuple[int, float, str]:
    query_normalized = normalize_text(query)
    candidate_normalized = normalize_text(candidate)
    ratio = round(
        SequenceMatcher(None, query_normalized, candidate_normalized).ratio() * 100,
        2,
    )
    if query_normalized == candidate_normalized:
        return 0, ratio, '完全同名'
    if query_normalized in candidate_normalized or candidate_normalized in query_normalized:
        return 1, ratio, '名称包含'
    return 2, ratio, '字符相似'


def _natural_version_key(value: str) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part.casefold())
        for part in re.findall(r'\d+|\D+', normalize_text(value))
    )


def rank_candidates(
    local: TemplateDocument,
    library: Sequence[RemoteTemplateMeta],
    limit: int = 20,
) -> list[CandidateMatch]:
    effective_limit = max(0, min(int(limit), 20))
    candidates = (
        remote for remote in library
        if local.template_type is TemplateType.ALL
        or remote.template_type is local.template_type
    )
    matches = [
        CandidateMatch(
            local_source=local.source,
            remote=remote,
            similarity=similarity,
            reason=reason,
        )
        for remote in candidates
        for _priority, similarity, reason in [_name_rank(local.search_name, remote.name)]
    ]
    matches.sort(key=lambda match: match.remote.template_id, reverse=True)
    matches.sort(key=lambda match: _natural_version_key(match.remote.version), reverse=True)
    matches.sort(key=lambda match: normalize_text(match.remote.name))
    matches.sort(key=lambda match: match.similarity, reverse=True)
    matches.sort(key=lambda match: _name_rank(local.search_name, match.remote.name)[0])
    return matches[:effective_limit]


def rank_candidates_by_code(
    local: TemplateDocument,
    library: Sequence[RemoteTemplateMeta],
    template_code: str,
    limit: int = 20,
) -> list[CandidateMatch]:
    """Return exact/contains code matches from the enabled template library."""

    effective_limit = max(0, min(int(limit), 20))
    query = normalize_text(template_code)
    if not query or effective_limit == 0:
        return []

    matches: list[tuple[int, CandidateMatch]] = []
    for remote in library:
        if (
            local.template_type is not TemplateType.ALL
            and remote.template_type is not local.template_type
        ):
            continue
        candidate_code = normalize_text(remote.template_code)
        if not candidate_code:
            continue
        if candidate_code == query:
            priority, similarity, reason = 0, 100.0, '编码完全匹配'
        elif query in candidate_code or candidate_code in query:
            similarity = round(
                SequenceMatcher(None, query, candidate_code).ratio() * 100,
                2,
            )
            priority, reason = 1, '编码包含'
        else:
            continue
        matches.append((priority, CandidateMatch(
            local_source=local.source,
            remote=remote,
            similarity=similarity,
            reason=reason,
        )))

    matches.sort(key=lambda item: item[1].remote.template_id, reverse=True)
    matches.sort(
        key=lambda item: _natural_version_key(item[1].remote.version),
        reverse=True,
    )
    matches.sort(key=lambda item: normalize_text(item[1].remote.name))
    matches.sort(key=lambda item: item[1].similarity, reverse=True)
    matches.sort(key=lambda item: item[0])
    return [match for _priority, match in matches[:effective_limit]]


def _occurrence_keys(items: Sequence[ScoreItem]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    keys: list[tuple[str, int]] = []
    for item in items:
        counts[item.description_norm] = counts.get(item.description_norm, 0) + 1
        keys.append((item.description_norm, counts[item.description_norm]))
    return keys


def _critical_missing_fields(item: ScoreItem) -> frozenset[str]:
    missing = set(item.missing_fields & _BASE_CRITICAL_FIELDS)
    if not item.description_norm:
        missing.add('description')
    if not item.parent_path_norm or any(not title for title in item.parent_path_norm):
        missing.add('parent_path')
    return frozenset(missing)


def _document_completeness_issues(document: TemplateDocument) -> tuple[str, ...]:
    issues = [f'parse_error:{error}' for error in document.errors]
    if not document.items:
        issues.append('empty_items')
    for item in document.items:
        for field_name in sorted(_critical_missing_fields(item)):
            issues.append(f'{item.source_ref or f"order:{item.order}"}:{field_name}')
    return tuple(issues)


def _difference(
    kind: str,
    local_item: ScoreItem | None,
    remote_item: ScoreItem | None,
    field_name: str,
    local_value: Any,
    remote_value: Any,
) -> Difference:
    return Difference(
        kind=kind,
        local_order=None if local_item is None else local_item.order,
        remote_order=None if remote_item is None else remote_item.order,
        field=field_name,
        local_value=local_value,
        remote_value=remote_value,
    )


def _paired_differences(
    local_item: ScoreItem,
    remote_item: ScoreItem,
    *,
    local_position: int,
    remote_position: int,
    description_changed: bool,
) -> list[Difference]:
    differences: list[Difference] = []
    if local_item.order != remote_item.order:
        differences.append(_difference(
            'ORDER_CHANGED', local_item, remote_item, 'order',
            local_item.order, remote_item.order,
        ))
    elif local_position != remote_position:
        differences.append(_difference(
            'ORDER_CHANGED', local_item, remote_item, 'position',
            local_position, remote_position,
        ))
    if local_item.parent_path_norm != remote_item.parent_path_norm:
        differences.append(_difference(
            'PATH_CHANGED', local_item, remote_item, 'parent_path',
            local_item.parent_path_raw, remote_item.parent_path_raw,
        ))
    if description_changed:
        differences.append(_difference(
            'DESCRIPTION_CHANGED', local_item, remote_item, 'description',
            local_item.description_raw, remote_item.description_raw,
        ))
    return differences


def compare_templates(
    local: TemplateDocument,
    remote: TemplateDocument,
) -> ComparisonResult:
    local_issues = _document_completeness_issues(local)
    remote_issues = _document_completeness_issues(remote)
    if local_issues or remote_issues:
        return ComparisonResult(
            status=ComparisonStatus.INCOMPLETE,
            local=local,
            remote=remote,
            differences=(Difference(
                kind='UNMAPPABLE',
                local_order=None,
                remote_order=None,
                field='completeness',
                local_value=local_issues,
                remote_value=remote_issues,
            ),),
            exact_count=0,
        )

    local_keys = _occurrence_keys(local.items)
    remote_keys = _occurrence_keys(remote.items)
    local_by_description: dict[str, list[int]] = {}
    remote_by_description: dict[str, list[int]] = {}
    for index, (description, _occurrence) in enumerate(local_keys):
        local_by_description.setdefault(description, []).append(index)
    for index, (description, _occurrence) in enumerate(remote_keys):
        remote_by_description.setdefault(description, []).append(index)

    pair_by_local: dict[int, tuple[int, bool]] = {}
    paired_remote: set[int] = set()

    for description, local_indices in local_by_description.items():
        remote_indices = remote_by_description.get(description, [])
        if len(local_indices) == len(remote_indices):
            for local_index, remote_index in zip(local_indices, remote_indices):
                pair_by_local[local_index] = (remote_index, False)
                paired_remote.add(remote_index)
            continue

        for local_index in local_indices:
            remote_index = next((
                index for index in remote_indices
                if index not in paired_remote
                and remote.items[index].order == local.items[local_index].order
            ), None)
            if remote_index is None:
                continue
            pair_by_local[local_index] = (remote_index, False)
            paired_remote.add(remote_index)

        remaining_local = (
            index for index in local_indices if index not in pair_by_local
        )
        remaining_remote = (
            index for index in remote_indices if index not in paired_remote
        )
        for local_index, remote_index in zip(remaining_local, remaining_remote):
            pair_by_local[local_index] = (remote_index, False)
            paired_remote.add(remote_index)

    for local_index, local_item in enumerate(local.items):
        if local_index in pair_by_local:
            continue
        remote_index = next(
            (
                index for index, remote_item in enumerate(remote.items)
                if index not in paired_remote and remote_item.order == local_item.order
            ),
            None,
        )
        if remote_index is not None:
            pair_by_local[local_index] = (remote_index, True)
            paired_remote.add(remote_index)

    differences: list[Difference] = []
    exact_count = 0
    for local_index, local_item in enumerate(local.items):
        pair = pair_by_local.get(local_index)
        if pair is None:
            differences.append(_difference(
                'LOCAL_ONLY', local_item, None, 'item',
                local_item.description_raw, None,
            ))
            continue
        remote_index, description_changed = pair
        pair_differences = _paired_differences(
            local_item,
            remote.items[remote_index],
            local_position=local_index + 1,
            remote_position=remote_index + 1,
            description_changed=description_changed,
        )
        differences.extend(pair_differences)
        if not pair_differences:
            exact_count += 1

    for remote_index, remote_item in enumerate(remote.items):
        if remote_index not in paired_remote:
            differences.append(_difference(
                'REMOTE_ONLY', None, remote_item, 'item',
                None, remote_item.description_raw,
            ))

    return ComparisonResult(
        status=(ComparisonStatus.DIFFERENT if differences else ComparisonStatus.EXACT),
        local=local,
        remote=remote,
        differences=tuple(differences),
        exact_count=exact_count,
    )


def _row_level(row: Mapping[str, Any], row_number: int, source: str) -> int:
    value = row.get('层级')
    try:
        level = int(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f'{source}: row {row_number} has invalid 层级 {value!r}') from None
    if level < 1:
        raise ValueError(f'{source}: row {row_number} has invalid 层级 {value!r}')
    return level


def _missing_score_fields(row: Mapping[str, Any]) -> frozenset[str]:
    missing = {
        field_name
        for column, field_name in _SCORE_FIELD_COLUMNS.items()
        if row.get(column) is None or normalize_text(row.get(column)) == ''
    }
    score_type = normalize_text(row.get('分数类型'))
    if score_type != '级差':
        missing.discard('level_difference')
    if score_type != '分数序列':
        missing.discard('score_sequence')
    return frozenset(missing)


def rows_to_template(
    rows: Sequence[Mapping[str, Any]],
    *,
    source: str,
    display_name: str,
    search_name: str,
    template_type: TemplateType,
) -> TemplateDocument:
    active_titles: dict[int, str] = {}
    items: list[ScoreItem] = []
    raw_rows: list[Mapping[str, Any]] = []

    for row_number, source_row in enumerate(rows, start=1):
        row = dict(source_row)
        raw_rows.append(row)
        level = _row_level(row, row_number, source)
        is_score = normalize_bool(row.get('评分细则')) is True
        name = row.get('要素名称')
        if not is_score:
            active_titles[level] = '' if name is None else str(name)
            for deeper_level in tuple(active_titles):
                if deeper_level > level:
                    del active_titles[deeper_level]
            continue

        parent_path = tuple(
            title for title_level, title in sorted(active_titles.items())
            if title_level < level
        )
        missing_fields = set(_missing_score_fields(row))
        if name is None or normalize_text(name) == '':
            missing_fields.add('description')
        if not parent_path:
            missing_fields.add('parent_path')
        items.append(ScoreItem.from_values(
            order=len(items) + 1,
            parent_path=parent_path,
            description=name,
            source_ref=f'row:{row_number}',
            minus_flag=row.get('扣分项'),
            editable_default_flag=row.get('可改默认分'),
            default_score=row.get('默认分'),
            highest_score=row.get('最高分'),
            lowest_score=row.get('最低分'),
            score_type=row.get('分数类型'),
            level_difference=row.get('级差'),
            score_sequence=row.get('分数序列'),
            ai_score_type=row.get('AI分数类型'),
            raw_payload=row,
            missing_fields=frozenset(missing_fields),
        ))

    return TemplateDocument(
        source=source,
        display_name=display_name,
        search_name=search_name,
        template_type=template_type,
        items=tuple(items),
        raw_rows=tuple(raw_rows),
    )


def _read_xlsx_rows(path: Path) -> list[Mapping[str, Any]]:
    workbook = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        worksheet = workbook.active
        iterator = worksheet.iter_rows(values_only=True)
        headers = list(next(iterator, ()))
        if headers != LOCAL_COLUMNS:
            raise ValueError(f'{path}: XLSX headers must exactly match {LOCAL_COLUMNS!r}')
        return [dict(zip(LOCAL_COLUMNS, values)) for values in iterator]
    finally:
        workbook.close()


def parse_local_template(
    path: Path,
    *,
    search_name: str | None = None,
    template_type: TemplateType | None = None,
) -> TemplateDocument:
    path = Path(path)
    if not path.is_file():
        raise ValueError(f'{path}: local template file does not exist')
    suffix = path.suffix.lower()
    if suffix not in {'.docx', '.xlsx'}:
        raise ValueError(f'{path}: unsupported local template suffix {path.suffix!r}')

    source = str(path)
    original_name = path.stem
    resolved_search_name = search_name if search_name is not None else derive_search_name(path)
    resolved_template_type = (
        template_type if template_type is not None else infer_template_type(original_name)
    )
    if not isinstance(resolved_template_type, TemplateType):
        resolved_template_type = TemplateType(resolved_template_type)

    try:
        rows = _read_xlsx_rows(path) if suffix == '.xlsx' else build_tree_rows(parse_docx(path))
    except ValueError as exc:
        message = str(exc)
        if source not in message:
            raise ValueError(f'{source}: {message}') from exc
        raise

    return rows_to_template(
        rows,
        source=source,
        display_name=path.name,
        search_name=resolved_search_name,
        template_type=resolved_template_type,
    )
