from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ecp_tools.integrations.browser import EncryptedSiteClient, SiteRequestProfile

from .browser import EtpSession

@dataclass(frozen=True)
class TemplatePage:
    rows: tuple[Mapping[str, Any], ...]
    total: int


@dataclass(frozen=True)
class TemplateDetailResponse:
    grid: tuple[Mapping[str, Any], ...]
    columns: tuple[Mapping[str, Any], ...]


class EtpTemplateClient:
    """Minimal ETP adapter containing only template-dedup endpoints."""

    def __init__(self, *, host: str, session: EtpSession) -> None:
        self.host = host.rstrip("/")
        self.session = session
        self._client = EncryptedSiteClient(
            SiteRequestProfile(
                host=self.host,
                base_path="",
                referer_path="/evaluate/",
                page_from_index="1@bidding",
            ),
            session,
        )

    def _post(self, path: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._client.post(path, payload)

    @staticmethod
    def _result_value(response: Mapping[str, Any]) -> Mapping[str, Any]:
        if response.get("successful") is False:
            raise RuntimeError(str(response.get("resultHint") or "ETP 请求失败"))
        value = response.get("resultValue")
        if not isinstance(value, Mapping):
            raise RuntimeError("ETP 响应缺少 resultValue")
        return value

    def list_templates(self, page_size: int, page_no: int) -> TemplatePage:
        response = self._post(
            "/ecppurmgmt/v1/api/deva/findCoList",
            {"evabidUseType": 1, "pageIndex": page_no, "pageSize": page_size},
        )
        value = self._result_value(response)
        rows = value.get("rows")
        total = value.get("total")
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise RuntimeError("ETP 模板列表格式异常")
        if isinstance(total, bool) or not isinstance(total, int):
            raise RuntimeError("ETP 模板总数格式异常")
        return TemplatePage(tuple(rows), total)

    def prefetch_payloads(self, template_ids: Sequence[str]) -> None:
        """Direct clients load each payload on demand; Agent adapters batch here."""

        return None

    def get_template_tree(self, template_id: str) -> tuple[Mapping[str, Any], ...]:
        response = self._post(
            f"/ecppurmgmt/v1/api/basicmgmt/detail/evaluate/template/{template_id}/tree",
            {},
        )
        results = self._result_value(response).get("results")
        if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
            raise RuntimeError("ETP 模板树格式异常")
        return tuple(results)

    def get_template_detail(self, template_id: str) -> TemplateDetailResponse:
        response = self._post(
            f"/ecppurmgmt/v1/api/basicmgmt/detail/evaluate/template/{template_id}",
            {},
        )
        results = self._result_value(response).get("results")
        if not isinstance(results, Mapping):
            raise RuntimeError("ETP 模板详情格式异常")
        grid = results.get("dataGrid")
        columns = results.get("dummyColumn")
        if not isinstance(grid, Sequence) or isinstance(grid, (str, bytes)):
            raise RuntimeError("ETP 模板详情数据格式异常")
        if not isinstance(columns, Sequence) or isinstance(columns, (str, bytes)):
            raise RuntimeError("ETP 模板详情列格式异常")
        return TemplateDetailResponse(tuple(grid), tuple(columns))
