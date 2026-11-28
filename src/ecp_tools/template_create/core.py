from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from .models import TemplateCreationPlan, TemplateMetadata, TemplateNode


TEMPLATE_TYPES = {
    "商务详评模板": 130117003,
    "技术详评模板": 130117004,
    "价格详评模板": 130117007,
}
MATERIAL_CATEGORIES = {
    "服务": 130118008,
    "电能表": 130118003,
    "电源物资": 130118004,
    "电源服务": 130118005,
    "辅助类物资": 130118006,
    "其他": 130118007,
    "设备": 130118001,
    "材料": 130118002,
}
FACTOR_TYPES = {"其他": 130099003}
SCORE_TYPES = {"级差": 130100001, "分数序列": 130100002}
AI_SCORE_TYPES = {"主观分": 240014001}
def _env_org_ids(env_name: str) -> tuple[int, ...]:
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return ()
    return tuple(int(x.strip()) for x in raw.replace("，", ",").split(",") if x.strip())


ORGANIZATION_IDS = _env_org_ids("ETP_DEFAULT_ORG_ID")
ECP_ORGANIZATION_IDS = _env_org_ids("ECP_DEFAULT_ORG_ID")
MAX_NODES = 2_000
MAX_PLAN_BYTES = 2 * 1024 * 1024


def _text(value: object, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _yes(value: object, default: bool = False) -> bool:
    text = _text(value)
    if not text:
        return default
    if text not in {"是", "否"}:
        raise ValueError(f"应填写‘是’或‘否’，实际为：{text}")
    return text == "是"


def _code(mapping: Mapping[str, int], value: object, field: str) -> int:
    text = _text(value)
    if text.lstrip("-").isdigit():
        return int(text)
    if text not in mapping:
        raise ValueError(f"{field}无法识别：{text or '空'}")
    return mapping[text]


def _score(value: object, field: str, *, required: bool = True) -> str:
    text = _text(value)
    if not text and not required:
        return ""
    try:
        Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field}不是有效数字：{text or '空'}") from exc
    return text


def build_metadata(
    *,
    name: str,
    template_type_label: str,
    material_category_label: str,
    version: str,
    lowest_score: str,
    highest_score: str,
    organization_ids: tuple[int, ...] = ORGANIZATION_IDS,
) -> TemplateMetadata:
    name = name.strip()
    if not name or len(name) > 200:
        raise ValueError("模板名称不能为空且不能超过 200 个字符")
    low = _score(lowest_score, "最低分")
    high = _score(highest_score, "最高分")
    if Decimal(low) > Decimal(high):
        raise ValueError("最低分不能高于最高分")
    return TemplateMetadata(
        name=name,
        report_title=name,
        template_type=_code(TEMPLATE_TYPES, template_type_label, "模板类型"),
        material_category=_code(MATERIAL_CATEGORIES, material_category_label, "模板分类"),
        version=(version.strip() or "v1")[:50],
        lowest_score=low,
        highest_score=high,
        organization_ids=organization_ids,
    )


def build_creation_plan(
    metadata: TemplateMetadata, rows: Sequence[Mapping[str, object]]
) -> TemplateCreationPlan:
    if not rows:
        raise ValueError("Excel 中没有可创建的要素")
    if len(rows) > MAX_NODES:
        raise ValueError(f"要素数量不能超过 {MAX_NODES}")
    nodes: list[TemplateNode] = []
    recent_at_level: dict[int, int] = {}
    for fallback_row, row in enumerate(rows, start=2):
        row_number = int(row.get("__row_number__", fallback_row))
        try:
            level = int(_text(row.get("层级")))
        except ValueError as exc:
            raise ValueError(f"第 {row_number} 行：层级必须是正整数") from exc
        if level < 1 or level > 20:
            raise ValueError(f"第 {row_number} 行：层级必须在 1 到 20 之间")
        name = _text(row.get("要素名称"))
        if not name:
            raise ValueError(f"第 {row_number} 行：要素名称不能为空")
        if len(name) > 2_000:
            raise ValueError(f"第 {row_number} 行：要素名称过长")
        parent_index = None if level == 1 else recent_at_level.get(level - 1)
        if level > 1 and parent_index is None:
            raise ValueError(f"第 {row_number} 行：找不到第 {level - 1} 级父要素")
        score_factor = _yes(row.get("评分细则"))
        try:
            node = TemplateNode(
                row_number=row_number,
                level=level,
                name=name,
                parent_index=parent_index,
                score_factor=score_factor,
                minus=_yes(row.get("扣分项"), False) if score_factor else False,
                update_default_score=_yes(row.get("可改默认分"), True) if score_factor else True,
                default_score=_score(row.get("默认分"), "默认分") if score_factor else "",
                factor_type=_code(FACTOR_TYPES, row.get("要素分类"), "要素分类") if score_factor else 130099003,
                score_type=_code(SCORE_TYPES, row.get("分数类型"), "分数类型") if score_factor else 130100001,
                highest_score=_score(row.get("最高分"), "最高分") if score_factor else "",
                lowest_score=_score(row.get("最低分"), "最低分") if score_factor else "",
                level_difference=_score(row.get("级差"), "级差", required=False) if score_factor else "",
                score_sequence=_text(row.get("分数序列")) if score_factor else "",
                ai_score_type=_code(AI_SCORE_TYPES, row.get("AI分数类型"), "AI分数类型") if score_factor else 240014001,
            )
        except ValueError as exc:
            raise ValueError(f"第 {row_number} 行：{exc}") from exc
        nodes.append(node)
        recent_at_level[level] = len(nodes) - 1
        for deeper in [key for key in recent_at_level if key > level]:
            recent_at_level.pop(deeper, None)
    plan = TemplateCreationPlan(metadata=metadata, nodes=tuple(nodes))
    parent_indexes = {node.parent_index for node in nodes if node.parent_index is not None}
    for index in parent_indexes:
        if nodes[index].score_factor:
            raise ValueError(f"第 {nodes[index].row_number} 行：评分细则不能再包含子要素")
    if len(json.dumps(plan.to_mapping(), ensure_ascii=False).encode("utf-8")) > MAX_PLAN_BYTES:
        raise ValueError("创建计划超过 2 MiB，请缩短要素文字或拆分模板")
    return plan


def summarize_plan(plan: TemplateCreationPlan) -> dict[str, Any]:
    by_level: dict[int, int] = {}
    for node in plan.nodes:
        by_level[node.level] = by_level.get(node.level, 0) + 1
    return {
        "node_count": len(plan.nodes),
        "score_factor_count": sum(node.score_factor for node in plan.nodes),
        "minus_count": sum(node.minus for node in plan.nodes),
        "levels": by_level,
        "preview": [node.to_mapping() for node in plan.nodes[:30]],
    }
