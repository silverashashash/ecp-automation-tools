from __future__ import annotations

from typing import Any, Mapping

from ecp_tools.agent import AgentTaskExecutor
from ecp_tools.tasks import OperationLevel


class AgentSubbidApi:
    def __init__(self, executor: AgentTaskExecutor) -> None:
        self.executor = executor

    def snapshot(
        self,
        *,
        task_id: str,
        agent_id: str,
        environment: str,
        procurement_type: str,
        project_code: str,
    ) -> Mapping[str, Any]:
        return self.executor.run(
            tool_code="etp.subbid.snapshot",
            execution_node=f"agent:{agent_id}",
            operation_level=OperationLevel.READ,
            payload={
                "environment": environment,
                "procurement_type": procurement_type,
                "project_code": project_code,
            },
            timeout_seconds=600,
            parent_task_id=task_id,
        )
