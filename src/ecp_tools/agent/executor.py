from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping

from ecp_tools.tasks import OperationLevel, SQLiteTaskRepository, TaskStatus
from ecp_tools.tasks.runner import NeedsLoginError

from .repository import AgentRepository


_ALLOWED_TOOL_CODES = {
    "etp.template_library.fetch",
    "etp.template_payload.fetch",
    "etp.template.create",
    "etp.template_relation.generate",
    "etp.template_relation.preflight",
    "etp.template_relation.execute",
    "etp.template_relation.verify",
    "etp.subbid.snapshot",
}


class AgentTaskExecutionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AgentTaskExecutor:
    repository: SQLiteTaskRepository
    agent_repository: AgentRepository

    def run(
        self,
        *,
        tool_code: str,
        execution_node: str,
        payload: Mapping[str, Any],
        timeout_seconds: int = 300,
        operation_level: OperationLevel = OperationLevel.READ,
        parent_task_id: str = "",
    ) -> Mapping[str, Any]:
        if tool_code not in _ALLOWED_TOOL_CODES:
            raise ValueError("不支持的 Agent 子任务")
        if not execution_node.startswith("agent:"):
            raise ValueError("执行设备标识无效")
        if tool_code in {"etp.template.create", "etp.template_relation.execute"} and operation_level is not OperationLevel.WRITE:
            raise ValueError("写入任务必须标记为写操作")
        child = self.repository.create_task(
            tool_code=tool_code,
            site="etp",
            execution_node=execution_node,
            operation_level=operation_level,
            payload=payload,
        )
        if parent_task_id:
            parent = self.repository.get(parent_task_id)
            if parent is None:
                raise AgentTaskExecutionError("task_missing", "主任务丢失")
            parent_result = dict(parent.result)
            parent_result["agent_task_id"] = child.task_id
            self.repository.update_status(
                parent_task_id,
                TaskStatus.RUNNING,
                progress=max(5, parent.progress),
                result=parent_result,
            )
        deadline = time.monotonic() + max(1, timeout_seconds)
        progress_signature: tuple[int, str] | None = None
        while time.monotonic() < deadline:
            self.agent_repository.expire_leases()
            current = self.repository.get(child.task_id)
            if current is None:
                raise AgentTaskExecutionError("task_missing", "执行设备子任务丢失")
            if parent_task_id:
                message = str(current.result.get("progress_message", ""))
                signature = (current.progress, message)
                if signature != progress_signature:
                    parent = self.repository.get(parent_task_id)
                    if parent is None:
                        raise AgentTaskExecutionError("task_missing", "主任务丢失")
                    parent_result = dict(parent.result)
                    parent_result["agent_task_id"] = child.task_id
                    parent_result["creation_progress"] = {
                        "message": message,
                        "log": current.result.get("progress_log", []),
                    }
                    parent_result["progress_message"] = message
                    parent_result["progress_log"] = current.result.get("progress_log", [])
                    self.repository.update_status(
                        parent_task_id,
                        TaskStatus.RUNNING,
                        progress=max(5, current.progress),
                        result=parent_result,
                    )
                    progress_signature = signature
            if current.status is TaskStatus.SUCCEEDED:
                return current.result
            if current.status is TaskStatus.NEEDS_LOGIN:
                raise NeedsLoginError(current.error_message or "ETP 需要登录")
            if current.status in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                raise AgentTaskExecutionError(
                    current.error_code or "operation_failed",
                    current.error_message or "执行设备任务失败",
                )
            time.sleep(1)
        self.repository.update_status(
            child.task_id,
            TaskStatus.CANCELLED,
            error_code="agent_timeout",
            error_message="执行设备响应超时",
        )
        raise AgentTaskExecutionError(
            "agent_timeout",
            "执行设备响应超时，请确认 Agent 在线后重试",
        )
