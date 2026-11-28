from __future__ import annotations

from typing import Any, Mapping

from ecp_tools.integrations.browser import BrowserCryptoSession, EncryptedSiteClient, SiteRequestProfile
from ecp_tools.subbid.models import MaterialInfo, SubbidInfo, SubbidSnapshot, text


_BASE_PATH = "/ecppurmgmt/v1/api"


def _mapping(value: object, message: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(message)
    return value


def _rows(value: object, message: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        raise RuntimeError(message)
    return value


def _count(value: object, message: str) -> int:
    if isinstance(value, bool):
        raise RuntimeError(message)
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise RuntimeError(message) from None
    if result < 0:
        raise RuntimeError(message)
    return result


class EtpSubbidClient:
    """ETP 采购项目准备只读接口。加解密由 Agent 本机的已登录浏览器完成。"""

    def __init__(
        self,
        session: BrowserCryptoSession,
        environment: str,
        procurement_type: str,
    ) -> None:
        if environment not in {"external", "internal"}:
            raise ValueError("ETP 环境无效")
        if procurement_type not in {"tender", "non_tender"}:
            raise ValueError("采购类型无效")
        self.environment = environment
        self.procurement_type = procurement_type
        self.client = EncryptedSiteClient(
            SiteRequestProfile(
                host=session.profile.host,
                base_path=_BASE_PATH,
                referer_path="/purchase/",
                page_from_index="1@bidding",
            ),
            session,
        )

    def _post(self, path: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        response = self.client.post(path, payload)
        if response.get("successful") is False:
            raise RuntimeError(str(response.get("resultHint") or "ETP 操作失败"))
        return response

    def _locate_project(self, project_code: str) -> Mapping[str, Any]:
        response = self._post(
            "/prjsetup/distribute/getPurprjMaitByCondition",
            {
                "pageIndex": 1,
                "pageSize": 15,
                "filter": f"purprjCode={project_code}",
            },
        )
        value = _mapping(response.get("resultValue"), "项目查询响应格式异常")
        projects = _rows(value.get("items"), "项目列表响应格式异常")
        exact = [item for item in projects if text(item.get("purprjCode")) == project_code]
        if not exact:
            raise RuntimeError(f"未找到采购项目 {project_code}")
        if len(exact) > 1:
            raise RuntimeError("项目编号命中多个项目，无法自动区分")
        return exact[0]

    def _list_subbids(self, project_id: str) -> list[Mapping[str, Any]]:
        response = self._post(
            "/prjsetup/crtsubbidbidpkgstructual/selectByPurchase",
            {"purprjId": project_id, "filter": ""},
        )
        return _rows(response.get("resultValue"), "分标列表响应格式异常")

    def _list_materials(self, project_id: str, request_view: str) -> list[Mapping[str, Any]]:
        all_rows: list[Mapping[str, Any]] = []
        expected_total: int | None = None
        page = 1
        while True:
            response = self._post(
                "/prjsetup/distribute/selectPurreqByPurchase",
                {
                    "pageIndex": page,
                    "pageSize": 500,
                    "filter": f"req={request_view}&purprjId={project_id}",
                },
            )
            value = _mapping(response.get("resultValue"), "物料响应格式异常")
            current_rows = _rows(value.get("rows"), "物料列表响应格式异常")
            total = _count(value.get("total"), "物料总数响应格式异常")
            if expected_total is None:
                expected_total = total
            elif total != expected_total:
                raise RuntimeError("物料分页过程中总数发生变化，请重新生成")
            if not current_rows and len(all_rows) < total:
                raise RuntimeError("物料分页提前结束，未生成不完整表格")
            all_rows.extend(current_rows)
            if len(all_rows) > total:
                raise RuntimeError("物料分页数量超过系统总数")
            if len(all_rows) == total:
                return all_rows
            page += 1

    def snapshot(self, project_code: str) -> SubbidSnapshot:
        normalized_code = text(project_code)
        if not normalized_code:
            raise ValueError("项目编号不能为空")
        project = self._locate_project(normalized_code)
        project_id = text(project.get("purprjId"))
        if not project_id:
            raise RuntimeError("项目响应缺少项目 ID")
        raw_subbids = self._list_subbids(project_id)
        request_view = text(raw_subbids[0].get("subbidId")) if raw_subbids else "-1"
        if not request_view:
            request_view = "-1"
        raw_materials = self._list_materials(project_id, request_view)
        return SubbidSnapshot(
            project_id=project_id,
            project_code=normalized_code,
            project_name=text(project.get("purprjName")),
            subbids=tuple(
                SubbidInfo(
                    subbid_id=text(item.get("subbidId")),
                    subbid_code=text(item.get("subbidCode")),
                    subbid_name=text(item.get("subbidName")),
                )
                for item in raw_subbids
            ),
            materials=tuple(
                MaterialInfo(
                    request_code=text(item.get("provReqUniqueCode")),
                    material_id=text(item.get("purreqId")),
                    current_subbid_id=text(item.get("subbidId")),
                    current_subbid_name=text(item.get("subbidName")),
                    current_package_id=text(item.get("bidpkgId")),
                    current_package_name=text(item.get("bidpkgName")),
                )
                for item in raw_materials
            ),
        )
