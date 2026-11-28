from __future__ import annotations

from typing import Any, Mapping, Sequence

from ecp_tools.agent import AgentTaskExecutor
from ecp_tools.tasks import OperationLevel


class AgentTemplateRelationApi:
    def __init__(self, executor: AgentTaskExecutor) -> None:
        self.executor = executor

    def run(
        self,
        *,
        command: str,
        task_id: str,
        agent_id: str,
        environment: str,
        procurement_type: str,
        project_code: str,
        rows: Sequence[Mapping[str, Any]] | None = None,
        write: bool = False,
        site: str = "etp",
    ) -> Mapping[str, Any]:
        payload: dict[str, Any] = {
            "environment": environment,
            "procurement_type": procurement_type,
            "project_code": project_code,
        }
        if site != "etp":
            payload["site"] = site
        if rows is not None:
            payload["rows"] = [dict(item) for item in rows]
        return self.executor.run(
            tool_code=command,
            execution_node=f"agent:{agent_id}",
            operation_level=OperationLevel.WRITE if write else OperationLevel.READ,
            payload=payload,
            timeout_seconds=1_800 if write else 600,
            parent_task_id=task_id,
        )
