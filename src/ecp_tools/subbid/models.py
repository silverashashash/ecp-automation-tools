from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


def text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _records(value: object, field: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        raise ValueError(f"{field} 数据格式异常")
    return value


def _reject_duplicate(values: list[str], label: str) -> None:
    present = [value for value in values if value]
    if len(present) != len(set(present)):
        raise ValueError(f"{label}存在重复值")


@dataclass(frozen=True)
class SubbidInfo:
    subbid_id: str
    subbid_code: str
    subbid_name: str


@dataclass(frozen=True)
class MaterialInfo:
    request_code: str
    material_id: str
    current_subbid_id: str
    current_subbid_name: str
    current_package_id: str
    current_package_name: str


@dataclass(frozen=True)
class SubbidSnapshot:
    project_id: str
    project_code: str
    project_name: str
    subbids: tuple[SubbidInfo, ...]
    materials: tuple[MaterialInfo, ...]

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "SubbidSnapshot":
        if not isinstance(value, Mapping):
            raise ValueError("项目快照格式异常")
        project_id = text(value.get("project_id"))
        project_code = text(value.get("project_code"))
        if not project_id or not project_code:
            raise ValueError("项目快照缺少项目 ID 或项目编号")

        subbids = tuple(
            SubbidInfo(
                subbid_id=text(item.get("subbid_id")),
                subbid_code=text(item.get("subbid_code")),
                subbid_name=text(item.get("subbid_name")),
            )
            for item in _records(value.get("subbids"), "分标")
        )
        materials = tuple(
            MaterialInfo(
                request_code=text(item.get("request_code")),
                material_id=text(item.get("material_id")),
                current_subbid_id=text(item.get("current_subbid_id")),
                current_subbid_name=text(item.get("current_subbid_name")),
                current_package_id=text(item.get("current_package_id")),
                current_package_name=text(item.get("current_package_name")),
            )
            for item in _records(value.get("materials"), "物料")
        )
        _reject_duplicate([item.subbid_id for item in subbids], "分标 ID")
        _reject_duplicate([item.material_id for item in materials], "物料 ID")
        return cls(
            project_id=project_id,
            project_code=project_code,
            project_name=text(value.get("project_name")),
            subbids=subbids,
            materials=materials,
        )
