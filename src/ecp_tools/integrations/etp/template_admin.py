from __future__ import annotations

from typing import Any, Mapping, Sequence

from ecp_tools.integrations.browser import (
    BrowserCryptoSession,
    EncryptedSiteClient,
    SiteRequestProfile,
)
from ecp_tools.integrations.ecp.config import business_base_path
from ecp_tools.tasks import OperationLevel

from .client import TemplatePage


class EtpTemplateAdminClient:
    """Minimal write adapter for ETP detailed-review template administration."""

    def __init__(self, session: BrowserCryptoSession, environment: str, *, site: str = "etp") -> None:
        if environment not in {"external", "internal"}:
            raise ValueError("环境无效")
        self.session = session
        self.site = site
        self.environment = environment
        raw_host = session.host.rstrip("/")
        base_path = business_base_path(site, raw_host)
        self._client = EncryptedSiteClient(
            SiteRequestProfile(
                host=raw_host,
                base_path=base_path,
                referer_path=f"{base_path}/evaluate/",
                page_from_index="1@bidding",
            ),
            session,
        )

    def _result_value(self, response: Mapping[str, Any]) -> Any:
        if response.get("successful") is False:
            raise RuntimeError(str(response.get("resultHint") or f"{self.site.upper()} 请求失败"))
        if "resultValue" not in response:
            raise RuntimeError("响应缺少 resultValue")
        return response["resultValue"]

    def _post(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        write: bool = False,
    ) -> Mapping[str, Any]:
        return self._client.post(
            path,
            payload,
            OperationLevel.WRITE if write else OperationLevel.READ,
        )

    def create_header(self, metadata: Mapping[str, object]) -> Mapping[str, Any]:
        response = self._post(
            "/ecppurmgmt/v1/api/deva/addTmplInfo",
            {
                "tmplName": metadata["name"],
                "rptTitle": metadata["report_title"],
                "evabidTmplType": metadata["template_type"],
                "evabidTmplMatCat": metadata["material_category"],
                "verNote": metadata["version"],
                "lowestLimScore": metadata["lowest_score"],
                "highestLimScore": metadata["highest_score"],
                "orgRlts": metadata["organization_ids"],
                "evabidUseType": 1,
            },
            write=True,
        )
        self._result_value(response)
        return response

    def list_templates(self, page_size: int, page_no: int) -> TemplatePage:
        response = self._post(
            "/ecppurmgmt/v1/api/deva/findCoList",
            {"evabidUseType": 1, "pageIndex": page_no, "pageSize": page_size},
        )
        value = self._result_value(response)
        if not isinstance(value, Mapping):
            raise RuntimeError("模板列表格式异常")
        rows = value.get("rows")
        total = value.get("total")
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise RuntimeError("模板列表格式异常")
        if isinstance(total, bool) or not isinstance(total, int):
            raise RuntimeError("模板总数格式异常")
        return TemplatePage(tuple(rows), total)

    def add_item(
        self,
        template_id: str,
        node: Mapping[str, object],
        parent_id: str | None,
    ) -> Mapping[str, Any]:
        yes_no = lambda value: 100038002 if value else 100038001
        payload: dict[str, Any] = {
            "parItemId": parent_id if parent_id is not None else "null",
            "itemName": node["name"],
            "scoreFactorFlag": yes_no(bool(node["score_factor"])),
            "crtAcctId": "123123",
            "updAcctId": "123123",
        }
        if node["score_factor"]:
            payload.update(
                {
                    "minusFlag": yes_no(bool(node["minus"])),
                    "updDftScoreFlag": yes_no(bool(node["update_default_score"])),
                    "dftScore": node["default_score"],
                    "devaFactorType": node["factor_type"],
                    "scoreType": node["score_type"],
                    "highestScore": node["highest_score"],
                    "lowestScore": node["lowest_score"],
                    "levDifScore": node["level_difference"],
                    "scoreSn": node["score_sequence"],
                    "aiScoreType": node["ai_score_type"],
                }
            )
        response = self._post(
            f"/ecppurmgmt/v1/api/basicmgmt/detail/evaluate/template/{template_id}/item/add",
            payload,
            write=True,
        )
        self._result_value(response)
        return response

    def get_tree(self, template_id: str) -> list[dict[str, Any]]:
        response = self._post(
            f"/ecppurmgmt/v1/api/basicmgmt/detail/evaluate/template/{template_id}/tree",
            {},
        )
        value = self._result_value(response)
        if not isinstance(value, Mapping):
            raise RuntimeError("模板树格式异常")
        rows = value.get("results")
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise RuntimeError("模板树格式异常")
        return [dict(row) for row in rows if isinstance(row, Mapping)]

    def sort_items(
        self, template_id: str, sort_map: Mapping[str, int]
    ) -> Mapping[str, Any]:
        response = self._post(
            f"/ecppurmgmt/v1/api/basicmgmt/detail/evaluate/template/{template_id}/sort",
            {"sortMap": {str(key): value for key, value in sort_map.items()}, "updAcctId": "123123"},
            write=True,
        )
        self._result_value(response)
        return response
