from __future__ import annotations

from typing import Any, Mapping

from ecp_tools.storage import ArtifactStore
from ecp_tools.storage.artifacts import safe_filename
from ecp_tools.tasks import SQLiteTaskRepository

from .agent_api import AgentSubbidApi
from .models import SubbidSnapshot
from .workbook import write_material_workbook


_XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SubbidApplication:
    def __init__(
        self,
        *,
        repository: SQLiteTaskRepository,
        artifacts: ArtifactStore,
        agent_api: AgentSubbidApi,
    ) -> None:
        self.repository = repository
        self.artifacts = artifacts
        self.agent_api = agent_api

    def _task_args(self, task_id: str) -> tuple[str, str, str, str]:
        task = self.repository.get(task_id)
        if task is None or task.tool_code != "etp.subbid.generate_report":
            raise RuntimeError("分标分包任务不存在")
        return (
            str(task.payload.get("agent_id", "")),
            str(task.payload.get("environment", "")),
            str(task.payload.get("procurement_type", "")),
            str(task.payload.get("project_code", "")),
        )

    def generate(self, task_id: str) -> Mapping[str, Any]:
        agent_id, environment, procurement_type, project_code = self._task_args(task_id)
        raw_snapshot = self.agent_api.snapshot(
            task_id=task_id,
            agent_id=agent_id,
            environment=environment,
            procurement_type=procurement_type,
            project_code=project_code,
        )
        snapshot = SubbidSnapshot.from_mapping(raw_snapshot)
        output = self.artifacts.output_directory(task_id) / safe_filename(
            f"物料分标分包_{snapshot.project_code}.xlsx"
        )
        stats = write_material_workbook(snapshot, output)
        artifact_id = self.repository.register_artifact(
            task_id=task_id,
            filename=output.name,
            path=output,
            media_type=_XLSX_TYPE,
        )
        return {
            "stage": "generated",
            "project_name": snapshot.project_name,
            "subbid_count": len(snapshot.subbids),
            "material_count": stats["output_rows"],
            "skipped_missing_request_code": stats["skipped_missing_request_code"],
            "ambiguous_request_codes": stats["ambiguous_request_codes"],
            "artifact_id": artifact_id,
            "filename": output.name,
        }
