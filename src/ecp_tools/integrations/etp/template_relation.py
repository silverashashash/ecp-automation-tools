from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ecp_tools.integrations.browser import BrowserCryptoSession, EncryptedSiteClient, SiteRequestProfile
from ecp_tools.integrations.ecp.config import business_base_path
from ecp_tools.tasks import OperationLevel


_BASE_PATH = "/ecpevabidmgmt/v1/api"


def _mapping(value: object, message: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(message)
    return value


def _list(value: object, message: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise RuntimeError(message)
    return [dict(item) for item in value if isinstance(item, Mapping)]


@dataclass(frozen=True)
class ProjectContext:
    project_id: str
    user_id: str
    project_name: str


class EtpTemplateRelationClient:
    """ETP 项目模板关联接口。所有加解密仍由已登录的专用浏览器完成。"""

    def __init__(
        self,
        session: BrowserCryptoSession,
        environment: str,
        procurement_type: str,
        *,
        site: str = "etp",
    ) -> None:
        if environment not in {"external", "internal"}:
            raise ValueError("环境无效")
        if procurement_type not in {"tender", "non_tender"}:
            raise ValueError("采购类型无效")
        page_index = "1" if procurement_type == "tender" else "3"
        self.site = site
        self.procurement_type = procurement_type
        raw_host = session.profile.host.rstrip("/")
        ecp_prefix = business_base_path(site, raw_host)
        self.client = EncryptedSiteClient(
            SiteRequestProfile(
                host=raw_host,
                base_path=f"{ecp_prefix}{_BASE_PATH}",
                referer_path=f"{ecp_prefix}/evaluate/",
                page_from_index=f"{page_index}@evabid_bidding",
            ),
            session,
        )

    def _post(self, path: str, payload: Mapping[str, Any], *, write: bool = False) -> Mapping[str, Any]:
        response = self.client.post(
            path,
            payload,
            operation_level=OperationLevel.WRITE if write else OperationLevel.READ,
        )
        if response.get("successful") is False:
            raise RuntimeError(str(response.get("resultHint") or f"{self.site.upper()} 操作失败"))
        return response

    def locate_and_activate(self, project_code: str) -> ProjectContext:
        response = self._post(
            "/common/userpurprj/purprjlistbyuser",
            {
                "fromPage": "after" if self.procurement_type == "tender" else "prvt",
                "pageType": "evabid_bidding",
                "sysFlag": "100043016",
                "purprjCode": project_code,
            },
        )
        value = _mapping(response.get("resultValue"), "项目查询响应格式异常")
        projects = _list(value.get("prjList"), "项目列表响应格式异常")
        exact = [item for item in projects if str(item.get("purprjCode", "")).strip() == project_code]
        project = (exact or projects)[0] if (exact or projects) else None
        if project is None:
            raise RuntimeError(f"未找到项目编号 {project_code}")
        project_id = str(project.get("purprjId", "")).strip()
        user_id = str(value.get("userAcctId", "")).strip()
        if not project_id or not user_id:
            raise RuntimeError("项目响应缺少项目 ID 或用户 ID")
        self._post(
            "/common/userpurprj/setuserpurprj",
            {"pId": project_id, "userId": user_id},
        )
        return ProjectContext(
            project_id=project_id,
            user_id=user_id,
            project_name=str(project.get("purprjName", "")).strip(),
        )

    def list_packages(self, project_id: str) -> list[dict[str, Any]]:
        import logging

        log = logging.getLogger("ecp_tools.template_relation")
        pid: Any = int(project_id) if project_id.isdigit() else project_id
        log.info("querylist start purprjId=%r", pid)
        response = self._post(
            "/pe/tmplpkg/querylist",
            {"purprjId": pid, "userAccId": "null"},
        )
        value = _mapping(response.get("resultValue"), "分包响应格式异常")
        items = _list(value.get("items"), "分包响应格式异常")
        log.info("querylist done items=%d", len(items))
        if not items:
            return []
        return _list(items[0].get("dataList"), "分包明细响应格式异常")

    def list_weight_types(self) -> list[dict[str, Any]]:
        response = self._post("/set/mergescore/showInputBox", {"purprjId": "null"})
        return _list(response.get("resultValue"), "权重类型响应格式异常")

    def list_weights(self) -> Mapping[str, Any]:
        response = self._post(
            "/set/mergescore/queryWtList",
            {"purprjId": "null", "bidpkgIds": [], "subbidIds": []},
        )
        raw = response.get("resultValue")
        if raw is None:
            return {"items": []}
        if isinstance(raw, list):
            if not raw:
                return {"items": []}
            if isinstance(raw[0], Mapping):
                return raw[0]
            return {"items": [item for item in raw if isinstance(item, Mapping)]}
        return _mapping(raw, "权重响应格式异常")

    def list_standard_templates(self, weight_type_id: object, template_type: str) -> list[dict[str, Any]]:
        response = self._post(
            "/pe/tmplpkg/findStdCoList",
            {
                "evabidUseType": 1,
                "purprjScoreWtTypeId": weight_type_id,
                "tmplType": template_type,
            },
        )
        return _list(response.get("resultValue"), "模板库响应格式异常")

    def list_price_formulas(self, package_ids: Sequence[object]) -> list[dict[str, Any]]:
        if not package_ids:
            return []
        response = self._post("/pe/tmplpkg/list", {"bidpkgIds": list(package_ids)})
        return _list(response.get("resultValue"), "价格公式响应格式异常")

    def associate(
        self,
        package_ids: Sequence[object],
        weight_type_id: object,
        template_id: object,
        template_type: str,
        user_id: object,
    ) -> Mapping[str, Any]:
        return self._post(
            "/pe/tmplpkg/relateBidpkg",
            {
                "bidpkgIds": list(package_ids),
                "userAccId": user_id,
                "type": template_type,
                "purprjScoreWtTypeId": weight_type_id,
                "evaTmplId": template_id,
                "tmplType": template_type,
            },
            write=True,
        )

    def initialize_price_parameters(
        self, package_ids: Sequence[object], formula_id: object
    ) -> list[dict[str, Any]]:
        response = self._post(
            "/pe/tmplpkg/intParam",
            {"bidpkgIds": list(package_ids), "userAccId": 1, "evabidTmplId": formula_id},
            write=True,
        )
        return _list(response.get("resultValue"), "价格参数响应格式异常")

    def save_price_parameters(
        self,
        package_ids: Sequence[object],
        parameter_ids: Sequence[object],
        parameter_values: Sequence[object],
    ) -> Mapping[str, Any]:
        return self._post(
            "/pe/tmplpkg/saveParamVal",
            {
                "bidpkgIds": list(package_ids),
                "paramIds": list(parameter_ids),
                "paramVals": list(parameter_values),
            },
            write=True,
        )

    def save_weights(
        self, package_ids: Sequence[object], business: object, technical: object, price: object
    ) -> Mapping[str, Any]:
        return self._post(
            "/set/mergescore/addBEvabidWt",
            {
                "purprjId": "null",
                "bidpkgIds": list(package_ids),
                "subbidIds": [],
                "busWt": str(business),
                "tecWt": str(technical),
                "priWt": price,
                "res1Wt": 0,
                "res2Wt": 0,
                "res3Wt": 0,
            },
            write=True,
        )
