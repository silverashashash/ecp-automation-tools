from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ecp_tools.storage import ArtifactStore
from ecp_tools.tasks import SQLiteTaskRepository, TaskStatus
from ecp_tools.tasks.models import safe_error_text

from .agent_api import AgentTemplateCreateApi
from .core import build_creation_plan, summarize_plan
from .models import TemplateCreationPlan, TemplateMetadata
from .word_parser import parse_review_docx
from .workbook import read_template_workbook, write_template_workbook


class PartialTemplateCreationError(RuntimeError):
    pass


class TemplateCreateApplication:
    def __init__(
        self,
        *,
        repository: SQLiteTaskRepository,
        artifacts: ArtifactStore,
        agent_api: AgentTemplateCreateApi,
    ) -> None:
        self.repository = repository
        self.artifacts = artifacts
        self.agent_api = agent_api

    def _plan_path(self, task_id: str) -> Path:
        return self.artifacts.create_task_directory(task_id) / "work" / "creation-plan.json"

    def convert_word(self, task_id: str, word_path: Path) -> Mapping[str, Any]:
        rows = parse_review_docx(word_path)
        if not rows:
            raise ValueError("Word 中没有解析出可用要素")
        output = self.artifacts.output_directory(task_id) / f"{Path(word_path).stem}-详评模板要素.xlsx"
        write_template_workbook(rows, output)
        artifact_id = self.repository.register_artifact(
            task_id=task_id,
            filename=output.name,
            path=output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        return {
            "stage": "converted",
            "row_count": len(rows),
            "artifact_id": artifact_id,
            "filename": output.name,
        }

    def prepare(
        self,
        task_id: str,
        metadata: TemplateMetadata,
        workbook_path: Path,
    ) -> Mapping[str, Any]:
        rows = read_template_workbook(workbook_path)
        plan = build_creation_plan(metadata, rows)
        path = self._plan_path(task_id)
        path.write_text(json.dumps(plan.to_mapping(), ensure_ascii=False), encoding="utf-8")
        return {
            "stage": "prepared",
            "metadata": metadata.to_mapping(),
            "summary": summarize_plan(plan),
        }

    def load_plan(self, task_id: str) -> TemplateCreationPlan:
        path = self._plan_path(task_id)
        if not path.is_file():
            raise RuntimeError("创建计划不存在，请重新上传 Excel")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, Mapping):
            raise RuntimeError("创建计划格式异常")
        return TemplateCreationPlan.from_mapping(value)

    def execute(self, task_id: str) -> Mapping[str, Any]:
        task = self.repository.get(task_id)
        if task is None or task.tool_code != "etp.template_create":
            raise RuntimeError("模板创建任务不存在")
        if task.result.get("stage") != "prepared":
            raise RuntimeError("任务尚未完成预检")
        agent_id = str(task.payload.get("agent_id", ""))
        site = str(task.payload.get("site") or task.site or "etp")
        environment = str(task.payload.get("environment", "external"))
        result = dict(
            self.agent_api.create(
                task_id=task_id,
                agent_id=agent_id,
                environment=environment,
                plan=self.load_plan(task_id),
                site=site,
            )
        )
        if result.get("stage") == "partial_failure":
            self.repository.update_status(
                task_id,
                TaskStatus.RUNNING,
                result=result,
                error_code="partial_failure",
                error_message=result.get("error_message", "模板已部分创建"),
            )
            raise PartialTemplateCreationError(
                safe_error_text(result.get("error_message") or f"模板已部分创建，请进入 {site.upper()} 人工检查")
            )
        return result
