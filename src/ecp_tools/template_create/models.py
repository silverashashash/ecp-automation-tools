from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class TemplateMetadata:
    name: str
    report_title: str
    template_type: int
    material_category: int
    version: str
    lowest_score: str
    highest_score: str
    organization_ids: tuple[int, ...]

    def to_mapping(self) -> dict[str, Any]:
        value = asdict(self)
        value["organization_ids"] = list(self.organization_ids)
        return value


@dataclass(frozen=True)
class TemplateNode:
    row_number: int
    level: int
    name: str
    parent_index: int | None
    score_factor: bool
    minus: bool
    update_default_score: bool
    default_score: str
    factor_type: int
    score_type: int
    highest_score: str
    lowest_score: str
    level_difference: str
    score_sequence: str
    ai_score_type: int

    def to_mapping(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TemplateCreationPlan:
    metadata: TemplateMetadata
    nodes: tuple[TemplateNode, ...]

    def to_mapping(self) -> dict[str, Any]:
        return {
            "template": self.metadata.to_mapping(),
            "nodes": [node.to_mapping() for node in self.nodes],
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "TemplateCreationPlan":
        metadata_value = dict(value["template"])
        metadata_value["organization_ids"] = tuple(metadata_value["organization_ids"])
        return cls(
            metadata=TemplateMetadata(**metadata_value),
            nodes=tuple(TemplateNode(**dict(node)) for node in value["nodes"]),
        )
