from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ecp_tools.agent import AgentTaskExecutor
from ecp_tools.integrations.etp.client import TemplateDetailResponse, TemplatePage


_ENABLED_TEMPLATE_USE_FLAG = "130121002"


class AgentTemplateApi:
    """Adapt targeted Agent task results to the existing template API."""

    def __init__(
        self,
        executor: AgentTaskExecutor,
        execution_node: str,
        environment: str,
        host: str,
    ) -> None:
        self.executor = executor
        self.execution_node = execution_node
        self.environment = environment
        self.host = host.rstrip("/")
        self._library: tuple[Mapping[str, Any], ...] | None = None
        self._payloads: dict[str, Mapping[str, Any]] = {}

    def list_templates(self, page_size: int, page_no: int) -> TemplatePage:
        if page_size < 1 or page_no < 1:
            raise ValueError("模板分页参数无效")
        if self._library is None:
            result = self.executor.run(
                tool_code="etp.template_library.fetch",
                execution_node=self.execution_node,
                payload={"environment": self.environment},
            )
            rows = result.get("templates")
            if not isinstance(rows, list):
                raise ValueError("执行设备返回的模板库格式异常")
            library: list[Mapping[str, Any]] = []
            for row in rows:
                if (
                    not isinstance(row, Mapping)
                    or str(row.get("useFlag", "")) != _ENABLED_TEMPLATE_USE_FLAG
                ):
                    raise ValueError("执行设备返回了无效或未启用的模板")
                library.append(dict(row))
            self._library = tuple(library)
        start = (page_no - 1) * page_size
        return TemplatePage(
            rows=self._library[start : start + page_size],
            total=len(self._library),
        )

    def prefetch_payloads(self, template_ids: Sequence[str]) -> None:
        pending = [
            template_id
            for template_id in dict.fromkeys(str(value) for value in template_ids)
            if template_id not in self._payloads
        ]
        for offset in range(0, len(pending), 5):
            batch = pending[offset : offset + 5]
            result = self.executor.run(
                tool_code="etp.template_payload.fetch",
                execution_node=self.execution_node,
                payload={
                    "environment": self.environment,
                    "template_ids": batch,
                },
            )
            rows = result.get("templates")
            if not isinstance(rows, list):
                raise ValueError("执行设备返回的模板详情格式异常")
            returned: dict[str, Mapping[str, Any]] = {}
            for row in rows:
                if not isinstance(row, Mapping):
                    raise ValueError("执行设备返回的模板详情格式异常")
                template_id = str(row.get("template_id", ""))
                if not template_id or template_id in returned:
                    raise ValueError("执行设备返回了重复或无效的模板详情")
                returned[template_id] = dict(row)
            if set(returned) != set(batch):
                raise ValueError("执行设备返回的模板详情与请求不一致")
            self._payloads.update(returned)

    def get_template_tree(self, template_id: str) -> tuple[Mapping[str, Any], ...]:
        self.prefetch_payloads((template_id,))
        rows = self._payloads[template_id].get("tree")
        if not isinstance(rows, list):
            raise ValueError("执行设备返回的模板树格式异常")
        return tuple(rows)

    def get_template_detail(self, template_id: str) -> TemplateDetailResponse:
        self.prefetch_payloads((template_id,))
        payload = self._payloads[template_id]
        grid = payload.get("detail_grid")
        columns = payload.get("detail_columns")
        if not isinstance(grid, list) or not isinstance(columns, list):
            raise ValueError("执行设备返回的模板详情格式异常")
        return TemplateDetailResponse(tuple(grid), tuple(columns))
