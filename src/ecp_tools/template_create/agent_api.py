from __future__ import annotations

from typing import Any, Mapping

from ecp_tools.agent import AgentTaskExecutor
from ecp_tools.tasks import OperationLevel

from .models import TemplateCreationPlan


class AgentTemplateCreateApi:
    def __init__(self, executor: AgentTaskExecutor) -> None:
        self.executor = executor

    def create(
        self,
        *,
        task_id: str,
        agent_id: str,
        environment: str,
        plan: TemplateCreationPlan,
        site: str = "etp",
    ) -> Mapping[str, Any]:
        payload = {"environment": environment, **plan.to_mapping()}
        if site != "etp":
            payload["site"] = site
        result = self.executor.run(
            tool_code="etp.template.create",
            execution_node=f"agent:{agent_id}",
            operation_level=OperationLevel.WRITE,
            payload=payload,
            timeout_seconds=1_800,
            parent_task_id=task_id,
        )
        if result.get("stage") not in {"complete", "partial_failure"}:
            raise RuntimeError("执行设备返回的模板创建结果格式异常")
        return result
