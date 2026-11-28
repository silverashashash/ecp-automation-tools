from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ecp_tools.integrations.browser import (
    BrowserCryptoSession,
    EncryptedSiteClient,
    SiteRequestProfile,
)


_HOSTS = {
    "external": "https://sgccetp.com.cn",
    "internal": "https://etp.sgcc.com.cn",
}


@dataclass(frozen=True)
class EtpProjectSummary:
    project_id: str
    project_code: str
    project_name: str
    procurement_type: str


class EtpProjectClient:
    """ETP adapter exposing only the read-only project lookup."""

    _LOOKUP_PATH = "/ecpevabidmgmt/v1/api/common/userpurprj/purprjlistbyuser"

    def __init__(self, session: BrowserCryptoSession, environment: str) -> None:
        try:
            host = _HOSTS[environment]
        except KeyError:
            raise ValueError("ETP 环境无效") from None
        self._client = EncryptedSiteClient(
            SiteRequestProfile(
                host=host,
                base_path="",
                referer_path="/evaluate/",
                page_from_index="1@evabid_bidding",
            ),
            session,
        )

    def lookup_projects(self, project_code: str) -> tuple[EtpProjectSummary, ...]:
        response = self._client.post(
            self._LOOKUP_PATH,
            {
                "fromPage": "after",
                "pageType": "evabid_bidding",
                "purprjCode": project_code,
            },
        )
        if response.get("successful") is False:
            raise RuntimeError(str(response.get("resultHint") or "ETP 项目查询失败"))
        result_value = response.get("resultValue")
        if not isinstance(result_value, Mapping):
            raise RuntimeError("ETP 响应缺少 resultValue")
        rows = result_value.get("prjList")
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise RuntimeError("ETP 项目列表格式异常")
        return tuple(self._summary(row) for row in rows if isinstance(row, Mapping))

    @staticmethod
    def _summary(row: Mapping[str, Any]) -> EtpProjectSummary:
        procurement_type = (
            row.get("purprjTypeName")
            or row.get("purTypeName")
            or row.get("purprjType")
            or row.get("purType")
            or ""
        )
        return EtpProjectSummary(
            project_id=str(row.get("purprjId", "")),
            project_code=str(row.get("purprjCode", "")),
            project_name=str(row.get("purprjName", "")),
            procurement_type=str(procurement_type),
        )
