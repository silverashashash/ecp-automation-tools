from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ecp_tools.integrations.browser import BrowserCryptoSession, EncryptedSiteClient

from .config import ECP_EXTERNAL


@dataclass(frozen=True)
class EcpProjectSummary:
    project_id: str
    project_code: str
    project_name: str
    procurement_type: str


class EcpClient:
    """ECP adapter exposing only the approved read-only project lookup."""

    _LOOKUP_PATH = "/ecpevabidmgmt/v1/api/common/userpurprj/purprjlistbyuser"

    def __init__(self, session: BrowserCryptoSession) -> None:
        self._client = EncryptedSiteClient(ECP_EXTERNAL, session)

    def lookup_projects(self, project_code: str) -> tuple[EcpProjectSummary, ...]:
        response = self._client.post(
            self._LOOKUP_PATH,
            {
                "fromPage": "after",
                "pageType": "evabid_bidding",
                "purprjCode": project_code,
            },
        )
        if response.get("successful") is False:
            raise RuntimeError(str(response.get("resultHint") or "ECP 项目查询失败"))
        result_value = response.get("resultValue")
        if not isinstance(result_value, Mapping):
            raise RuntimeError("ECP 响应缺少 resultValue")
        rows = result_value.get("prjList")
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise RuntimeError("ECP 项目列表格式异常")
        return tuple(self._summary(row) for row in rows if isinstance(row, Mapping))

    @staticmethod
    def _summary(row: Mapping[str, Any]) -> EcpProjectSummary:
        procurement_type = (
            row.get("purprjTypeName")
            or row.get("purTypeName")
            or row.get("purprjType")
            or row.get("purType")
            or ""
        )
        return EcpProjectSummary(
            project_id=str(row.get("purprjId", "")),
            project_code=str(row.get("purprjCode", "")),
            project_name=str(row.get("purprjName", "")),
            procurement_type=str(procurement_type),
        )
