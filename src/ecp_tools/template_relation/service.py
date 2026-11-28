from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ecp_tools.storage import ArtifactStore
from ecp_tools.tasks import SQLiteTaskRepository

from .agent_api import AgentTemplateRelationApi
from .workbook import read_relation_workbook, write_import_workbook, write_verification_workbook


_XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TemplateRelationApplication:
    def __init__(self, *, repository: SQLiteTaskRepository, artifacts: ArtifactStore, agent_api: AgentTemplateRelationApi) -> None:
        self.repository = repository
        self.artifacts = artifacts
        self.agent_api = agent_api

    def _rows_path(self, task_id: str) -> Path:
        return self.artifacts.create_task_directory(task_id) / "work" / "relation-rows.json"

    def _task_args(self, task_id: str) -> tuple[str, str, str, str, str]:
        task = self.repository.get(task_id)
        if task is None:
            raise RuntimeError("关联任务不存在")
        return (
            str(task.payload.get("agent_id", "")),
            str(task.payload.get("site") or task.site or "etp"),
            str(task.payload.get("environment", "external")),
            str(task.payload.get("procurement_type", "")),
            str(task.payload.get("project_code", "")),
        )

    def generate(self, task_id: str) -> Mapping[str, Any]:
        agent_id, site, environment, procurement_type, project_code = self._task_args(task_id)
        result = self.agent_api.run(
            command="etp.template_relation.generate", task_id=task_id, agent_id=agent_id,
            site=site, environment=environment, procurement_type=procurement_type, project_code=project_code,
        )
        packages = result.get("packages")
        if not isinstance(packages, list):
            raise RuntimeError("执行设备返回的分包数据格式异常")
        output = self.artifacts.output_directory(task_id) / f"关联模板_{project_code}.xlsx"
        write_import_workbook(packages, output)
        artifact_id = self.repository.register_artifact(
            task_id=task_id, filename=output.name, path=output, media_type=_XLSX_TYPE
        )
        compact = dict(result)
        compact.pop("packages", None)
        return {**compact, "stage": "generated", "artifact_id": artifact_id, "filename": output.name}

    def prepare(self, task_id: str, workbook_path: Path) -> Mapping[str, Any]:
        rows = read_relation_workbook(workbook_path)
        self._rows_path(task_id).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        agent_id, site, environment, procurement_type, project_code = self._task_args(task_id)
        return self.agent_api.run(
            command="etp.template_relation.preflight", task_id=task_id, agent_id=agent_id,
            site=site, environment=environment, procurement_type=procurement_type, project_code=project_code,
            rows=rows,
        )

    def _load_rows(self, task_id: str) -> list[dict[str, Any]]:
        path = self._rows_path(task_id)
        if not path.is_file():
            raise RuntimeError("预检数据不存在，请重新上传导入表")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, list):
            raise RuntimeError("预检数据格式异常")
        return [dict(item) for item in value if isinstance(item, Mapping)]

    def execute(self, task_id: str) -> Mapping[str, Any]:
        agent_id, site, environment, procurement_type, project_code = self._task_args(task_id)
        return self.agent_api.run(
            command="etp.template_relation.execute", task_id=task_id, agent_id=agent_id,
            site=site, environment=environment, procurement_type=procurement_type, project_code=project_code,
            rows=self._load_rows(task_id), write=True,
        )

    def verify(self, task_id: str) -> Mapping[str, Any]:
        agent_id, site, environment, procurement_type, project_code = self._task_args(task_id)
        result = self.agent_api.run(
            command="etp.template_relation.verify", task_id=task_id, agent_id=agent_id,
            site=site, environment=environment, procurement_type=procurement_type, project_code=project_code,
        )
        records = result.get("records")
        if not isinstance(records, list):
            raise RuntimeError("执行设备返回的核对数据格式异常")
        output = self.artifacts.output_directory(task_id) / f"关联核对_{project_code}.xlsx"
        write_verification_workbook(records, output)
        artifact_id = self.repository.register_artifact(
            task_id=task_id, filename=output.name, path=output, media_type=_XLSX_TYPE
        )
        compact = dict(result)
        compact.pop("records", None)
        return {**compact, "stage": "verified", "artifact_id": artifact_id, "filename": output.name}
