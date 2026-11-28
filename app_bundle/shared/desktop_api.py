from __future__ import annotations

from typing import Any, Mapping

from ecp_tools.integrations.browser import (
    BrowserCryptoSession,
    EncryptedSiteClient,
    SiteRequestProfile,
)
from ecp_tools.integrations.ecp.config import business_base_path
from ecp_tools.tasks import OperationLevel


SITE_HOSTS: dict[tuple[str, str], str] = {
    ("etp", "external"): "https://sgccetp.com.cn",
    ("etp", "internal"): "https://etp.sgcc.com.cn",
    ("ecp", "external"): "https://ecp.sgcc.com.cn",
    ("ecp", "internal"): "https://ecp.sgcc.com.cn",
}


class DesktopApiClient:
    """Browser-backed adapters for the ECP and ETP workbench tools."""

    def __init__(
        self,
        session: BrowserCryptoSession,
        *,
        site: str = "etp",
        environment: str = "external",
        pfi: int = 1,
        page_type: str = "bidding",
        decrypt_timeout_seconds: int = 60,
    ) -> None:
        self.session = session
        self.site = site
        self.environment = environment
        self.pfi = int(pfi)
        self.page_type = page_type
        self.decrypt_timeout_seconds = decrypt_timeout_seconds
        self.from_page = "after" if self.pfi == 1 else "prvt"

        self.host = session.profile.host.rstrip("/")
        self.base_path = business_base_path(site, self.host)
        if self.host != SITE_HOSTS.get((site, environment)):
            raise ValueError(f"所选环境 {site}/{environment} 与浏览器会话地址 {self.host} 不一致")

    def _client(
        self,
        *,
        pfi: int | None = None,
        page_type: str | None = None,
        referer_path: str = "/evaluate/",
    ) -> EncryptedSiteClient:
        resolved_pfi = self.pfi if pfi is None else int(pfi)
        resolved_page_type = self.page_type if page_type is None else page_type
        return EncryptedSiteClient(
            SiteRequestProfile(
                host=self.host,
                base_path=self.base_path,
                referer_path=f"{self.base_path}{referer_path}",
                page_from_index=f"{resolved_pfi}@{resolved_page_type}",
                sys_flag="100043016",
            ),
            self.session,
            decrypt_timeout_seconds=self.decrypt_timeout_seconds,
        )

    def _post(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        pfi: int | None = None,
        page_type: str | None = None,
        referer_path: str = "/evaluate/",
        operation_level: OperationLevel = OperationLevel.READ,
    ) -> Mapping[str, Any]:
        client = self._client(pfi=pfi, page_type=page_type, referer_path=referer_path)
        return client.post(path, payload, operation_level=operation_level)

    def _post_procurement(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        pfi: int | None = None,
        operation_level: OperationLevel = OperationLevel.READ,
    ) -> Mapping[str, Any]:
        # Windows 12 selects the HTTP header by procurement type, but always
        # sends 1@bidding in the encrypted ECP procurement payload.
        if self.site == "ecp":
            payload = {**payload, "pageFromIndex": "1@bidding"}
        response = self._post(path, payload, pfi=pfi, page_type="bidding", operation_level=operation_level)
        if self.site == "ecp" and operation_level is OperationLevel.READ:
            if response.get("successful") is False or response.get("resultValue") is None:
                raise RuntimeError(str(response.get("resultHint") or f"ECP 采购准备接口未返回数据：{path}"))
        return response

    def _procurement_page(
        self, response: Mapping[str, Any], rows_key: str, count_key: str
    ) -> tuple[list[Mapping[str, Any]], int]:
        value = response.get("resultValue")
        rows = value.get(rows_key) if isinstance(value, Mapping) else None
        count = value.get(count_key) if isinstance(value, Mapping) else None
        if self.site == "ecp" and (not isinstance(rows, list) or count is None):
            raise RuntimeError(f"ECP 采购准备列表响应缺少有效的 {rows_key}/{count_key}")
        return (list(rows) if isinstance(rows, list) else []), int(count or 0)

    def _project_result(self, response: Mapping[str, Any]) -> Mapping[str, Any]:
        value = response.get("resultValue")
        if self.site == "ecp":
            if response.get("successful") is False:
                raise RuntimeError(str(response.get("resultHint") or "ECP 项目查询失败"))
            if not isinstance(value, Mapping) or not isinstance(value.get("prjList"), list):
                raise RuntimeError("ECP 项目查询响应缺少有效的 prjList 列表，请检查登录或项目权限")
        return value if isinstance(value, Mapping) else {}

    # ── 全阶段项目查询（覆盖采购准备 + 开评标、招标 pfi=1 + 非招标 pfi=3）──

    def lookup_projects_all_stages(
        self, project_code: str, procurement_type: str = "all"
    ) -> list[dict[str, str]]:
        code = project_code.strip()
        if not code:
            return []
        found: dict[str, dict[str, str]] = {}
        errors: list[str] = []

        if procurement_type == "tender":
            prep_targets = ((1, "招标采购"),)
            eval_targets = ((1, "after", "招标采购"),)
        elif procurement_type == "non_tender":
            prep_targets = ((3, "非招标"),)
            eval_targets = ((3, "prvt", "非招标"),)
        else:
            prep_targets = ((1, "招标采购"), (3, "非招标"))
            eval_targets = ((1, "after", "招标采购"), (3, "prvt", "非招标"))

        # 1. 采购项目准备阶段（getPurprjMaitByCondition）
        for pfi, ptype_label in prep_targets:
            try:
                items, _ = self.getPurprjMaitByCondition(code, pfi=pfi)
                for row in items:
                    pid = str(row.get("purprjId") or "").strip()
                    pcode = str(row.get("purprjCode") or "").strip()
                    pname = str(row.get("purprjName") or "").strip()
                    if not pid:
                        continue
                    found.setdefault(
                        pid,
                        {
                            "project_id": pid,
                            "project_code": pcode,
                            "project_name": pname,
                            "procurement_type": ptype_label,
                            "stage": "采购准备",
                        },
                    )
            except Exception as exc:
                errors.append(str(exc))

        # 2. 开评标阶段（purprjlistbyuser）
        for pfi, from_page, ptype_label in eval_targets:
            try:
                rows = self.purprjlistbyuser(
                    purprj_code=code, pfi=pfi, from_page=from_page
                )
                for row in rows:
                    pid = str(row.get("purprjId") or "").strip()
                    pcode = str(row.get("purprjCode") or "").strip()
                    pname = str(row.get("purprjName") or "").strip()
                    if not pid:
                        continue
                    found.setdefault(
                        pid,
                        {
                            "project_id": pid,
                            "project_code": pcode,
                            "project_name": pname,
                            "procurement_type": ptype_label,
                            "stage": "开评标",
                        },
                    )
            except Exception as exc:
                errors.append(str(exc))

        if not found and errors:
            if self.site == "ecp":
                raise RuntimeError(f"ECP 项目查询未完成：{errors[0]}")
            # 若全军覆没且存在登录/加密报错，向外透传首条核心错误
            for err in errors:
                if any(k in err for k in ("登录", "token", "cookie", "加密", "浏览器")):
                    raise RuntimeError(err)

        # 精确匹配项目编号排最前
        results = list(found.values())
        results.sort(key=lambda r: (r["project_code"] != code, r["project_code"]))
        return results

    def purprjlistbyuser(
        self,
        *,
        purprj_code: str = "",
        purprj_name: str = "",
        pfi: int | None = None,
        from_page: str | None = None,
    ) -> list[Mapping[str, Any]]:
        resolved_pfi = self.pfi if pfi is None else int(pfi)
        resolved_from = from_page or ("after" if resolved_pfi == 1 else "prvt")
        param: dict[str, Any] = {
            "fromPage": resolved_from,
            "pageType": "evabid_bidding",
        }
        if purprj_code:
            param["purprjCode"] = purprj_code
        if purprj_name:
            param["purprjName"] = purprj_name
        res = self._post(
            "/ecpevabidmgmt/v1/api/common/userpurprj/purprjlistbyuser",
            param,
            pfi=resolved_pfi,
            page_type="evabid_bidding",
        )
        rows = self._project_result(res).get("prjList")
        return list(rows) if isinstance(rows, list) else []

    # ── 12 ETP 分标分包完整接口链（1:1 复刻 ecpApi.py）──

    def getPurprjMaitByCondition(
        self, purprj_code: str, page_size: int = 15, page_no: int = 1, pfi: int | None = None
    ) -> tuple[list[Mapping[str, Any]], int]:
        res = self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/distribute/getPurprjMaitByCondition",
            {
                "pageIndex": page_no,
                "pageSize": page_size,
                "filter": f"purprjCode={purprj_code}",
            },
            pfi=pfi,
        )
        return self._procurement_page(res, "items", "itemCount")

    def getSubFromPrj(self, purprj_id: Any) -> list[Mapping[str, Any]]:
        res = self._post_procurement(
            f"/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/getSubFromPrj/{purprj_id}",
            {},
        )
        rv = res.get("resultValue")
        return list(rv) if isinstance(rv, list) else []

    def selectPurreqByPurchase(
        self, purprj_id: Any, req: Any = -1, page_size: int = 500, page_no: int = 1
    ) -> tuple[list[Mapping[str, Any]], int]:
        res = self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/distribute/selectPurreqByPurchase",
            {
                "pageIndex": page_no,
                "pageSize": page_size,
                "filter": f"req={req}&purprjId={purprj_id}",
            },
        )
        return self._procurement_page(res, "rows", "total")

    def addReq(self, subbid_id: Any, purreq_ids: list[Any]) -> Mapping[str, Any]:
        return self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/addReq",
            {
                "subbidId": int(subbid_id),
                "purreqId": [int(i) for i in purreq_ids],
            },
            operation_level=OperationLevel.WRITE,
        )

    def selectByPurchase(self, purprj_id: Any) -> list[Mapping[str, Any]]:
        res = self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/selectByPurchase",
            {"purprjId": str(purprj_id), "filter": ""},
        )
        rv = res.get("resultValue")
        return list(rv) if isinstance(rv, list) else []

    def addBidPkg(self, subbid_id: Any, count: int) -> Mapping[str, Any]:
        return self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/addBidPkg",
            {"bidPkgCount": str(count), "subbidId": str(subbid_id)},
            operation_level=OperationLevel.WRITE,
        )

    def selectBidpkgTree(self, subbid_id: Any) -> Mapping[str, Any]:
        res = self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/selectBsubbidAndBBidpkgAndPMA",
            {"subbidId": str(subbid_id), "filter": ""},
        )
        rv = res.get("resultValue")
        return rv if isinstance(rv, Mapping) else {}

    def addMat(
        self, bid_pkg_id: Any, purreq_ids: list[Any], subbid_id: Any, purprj_id: Any
    ) -> Mapping[str, Any]:
        return self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/addMat",
            {
                "bidPkgId": int(bid_pkg_id),
                "purreqIds": [int(i) for i in purreq_ids],
                "subbidId": str(subbid_id),
                "purprjId": str(purprj_id),
            },
            operation_level=OperationLevel.WRITE,
        )

    def updatePredictedPurAmount(
        self, bid_pkg_id: Any, purreq_ids: list[Any], subbid_id: Any, purprj_id: Any
    ) -> Mapping[str, Any]:
        return self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/updatePredictedPurAmount",
            {
                "bidPkgId": int(bid_pkg_id),
                "purreqIds": [int(i) for i in purreq_ids],
                "subbidId": str(subbid_id),
                "purprjId": str(purprj_id),
            },
            operation_level=OperationLevel.WRITE,
        )

    def getBidPkgDetailBySubbid(self, subbid_id: Any) -> Mapping[str, Any]:
        res = self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/getBidPkgDetailBySubbid",
            {"subbidId": str(subbid_id)},
        )
        rv = res.get("resultValue")
        return rv if isinstance(rv, Mapping) else {}

    def saveBidPkgSetUp(
        self, subbid_id: Any, bidpkg_vo_list: list[dict[str, Any]], excd_lim_note_mode: int = 130060003
    ) -> Mapping[str, Any]:
        return self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/saveBidPkgSetUp",
            {
                "index": 0,
                "bidpkgVoList": bidpkg_vo_list,
                "bidpkgExcdLimNoteMode": excd_lim_note_mode,
                "subbidId": str(subbid_id),
            },
            operation_level=OperationLevel.WRITE,
        )

    def selectPurreqInfo(
        self, subbid_id: Any, index: int = 2, page_size: int = 500, page_no: int = 1
    ) -> tuple[list[Mapping[str, Any]], int]:
        res = self._post_procurement(
            "/ecppurmgmt/v1/api/prjsetup/crtsubbidbidpkgstructual/selectPurreqInfo",
            {
                "pageIndex": page_no,
                "pageSize": page_size,
                "filter": f"index={index}&subbidId={subbid_id}",
            },
        )
        return self._procurement_page(res, "items", "itemCount")

    # ── 通用项目激活 & 07 报表规则接口 ──

    def purprjlistbyuser_with_user(
        self,
        *,
        purprj_code: str = "",
        pfi: int | None = None,
        page_type: str = "evabid_bidding",
    ) -> tuple[list[Mapping[str, Any]], Any]:
        resolved_pfi = self.pfi if pfi is None else int(pfi)
        resolved_from = "after" if resolved_pfi == 1 else "prvt"
        param: dict[str, Any] = {
            "fromPage": resolved_from,
            "pageType": page_type,
        }
        if purprj_code:
            param["purprjCode"] = purprj_code
        res = self._post(
            "/ecpevabidmgmt/v1/api/common/userpurprj/purprjlistbyuser",
            param,
            pfi=resolved_pfi,
            page_type=page_type,
        )
        rv = self._project_result(res)
        rows = rv.get("prjList")
        user_id = rv.get("userAcctId")
        if self.site == "ecp" and rows and user_id in (None, ""):
            raise RuntimeError("ECP 项目查询响应缺少 userAcctId，无法激活项目")
        return (list(rows) if isinstance(rows, list) else []), user_id

    def setuserpurprj(self, p_id: Any, user_id: Any, *, page_type: str | None = None) -> Any:
        res = self._post(
            "/ecpevabidmgmt/v1/api/common/userpurprj/setuserpurprj",
            {"pId": p_id, "userId": user_id},
            page_type=page_type or self.page_type,
            operation_level=OperationLevel.WRITE,
        )
        return res.get("resultValue")

    def purprjBidTree(self) -> Mapping[str, Any]:
        return self._post(
            "/ecpexpscore/v1/api/pe/SetEvaReport/purprjBidTree",
            {},
            page_type="evabid_bidding",
        )

    def purprjBidTab(self, sub_ids: list[Any]) -> Mapping[str, Any]:
        return self._post(
            "/ecpexpscore/v1/api/pe/SetEvaReport/purprjBidTab",
            {"subbidIds": sub_ids},
            page_type="evabid_bidding",
        )

    def evaAveScoreRule(self, sub_id: Any, is_tech: bool = False) -> Mapping[str, Any]:
        res = self._post(
            f"/ecpexpscore/v1/api/pe/SetEvaReport/evaAveScoreRule/{sub_id}",
            {"scoreWtTypeProp": 130024002 if is_tech else 130024001},
            page_type="evabid_bidding",
        )
        rv = res.get("resultValue")
        return rv if isinstance(rv, Mapping) else {}

    def evaAveScoreRule_upd(
        self, rule_info: Mapping[str, Any], is_tech: bool = False, rule_type: int = 130027002
    ) -> Mapping[str, Any]:
        return self._post(
            "/ecpexpscore/v1/api/pe/SetEvaReport/evaAveScoreRule/upd",
            {
                "mutexBoundaryPositiveVal": "",
                "mutexBoundaryNegativeVal": "",
                "mutexNumPositiveVal": "",
                "mutexNumNegativeVal": "",
                "evabidAveScoreRuleId": rule_info.get("evabidAveScoreRuleId"),
                "aveScoreRuleType": rule_type,
                "subbidId": rule_info.get("subbidId"),
                "scoreWtTypeProp": 130024002 if is_tech else 130024001,
            },
            page_type="evabid_bidding",
            operation_level=OperationLevel.WRITE,
        )

    def getProgressInfo(self, p_key: str) -> Mapping[str, Any]:
        import time

        for _ in range(120):
            res = self._post(
                "/ecppurmgmt//v1/api/common/getProgressInfo",
                {"key": p_key},
                page_type="evabid_bidding",
            )
            rv = res.get("resultValue")
            if isinstance(rv, Mapping) and rv.get("code") in ("finished", 0, "0", 200, "200", "success"):
                return rv
            time.sleep(0.5)
        return {"code": "timeout"}

    def totSocreRankRule(self, sub_id: Any) -> Mapping[str, Any]:
        res = self._post(
            f"/ecpexpscore/v1/api/pe/SetEvaReport/totSocreRankRule/{sub_id}",
            {},
            page_type="evabid_bidding",
        )
        rv = res.get("resultValue")
        return rv if isinstance(rv, Mapping) else {}

    def totSocreRankRule_upd(
        self, rule_info: Mapping[str, Any], sub_id: Any, rank_rules: list[int | None]
    ) -> Mapping[str, Any]:
        ranks = [("null" if v in (None, "") else v) for v in (rank_rules + [None] * 6)[:6]]
        return self._post(
            "/ecpexpscore/v1/api/pe/SetEvaReport/totSocreRankRule/upd",
            {
                "firstRankRule": ranks[0],
                "secondRankRule": ranks[1],
                "thirdRankRule": ranks[2],
                "fourthRankRule": ranks[3],
                "fifthRankRule": ranks[4],
                "sixTimesRankRule": ranks[5],
                "totSocreRankRuleId": rule_info.get("totSocreRankRuleId"),
                "subbidId": sub_id,
            },
            page_type="evabid_bidding",
            operation_level=OperationLevel.WRITE,
        )

    # ── 11 中标通知书附件上传接口（1:1 复刻 ecpApi.py）──

    def selWinbidLetter(
        self, purprj_id: Any, page_index: int = 1, page_size: int = 100
    ) -> Mapping[str, Any]:
        res = self._post(
            "/ecpevabidmgmt/v1/api/sel/winbidLetter/selWinbidLetter",
            {
                "pageIndex": page_index,
                "pageSize": page_size,
                "purprjId": purprj_id,
            },
            page_type="bidding",
        )
        rv = res.get("resultValue")
        if self.site == "ecp":
            if res.get("successful") is False:
                raise RuntimeError(str(res.get("resultHint") or "ECP 通知书列表查询失败"))
            if not isinstance(rv, Mapping) or not isinstance(rv.get("rows"), list):
                raise RuntimeError("ECP 通知书列表响应缺少 rows，请检查项目和登录状态")
        return rv if isinstance(rv, Mapping) else {}

    def upload_ntf_file(self, local_file_path: str) -> Mapping[str, Any]:
        """multipart/form-data 上传通知书附件（响应不加密，文件字段名 file_input）。"""
        import json
        import os
        from urllib.parse import urlparse

        import requests

        token = self.session.token()
        cookie = self.session.cookie_header()
        parsed = urlparse(self.host)
        url = f"{self.host}{self.base_path}/ecpevabidmgmt/v1/api/sel/winbidLetter/uploadFile"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Cookie": cookie,
            "Host": parsed.netloc,
            "Origin": self.host,
            "Referer": f"{self.host}{self.base_path}/evaluate/",
            "User-Agent": "Mozilla/5.0 AppleWebKit/537.36 Chrome Safari/537.36",
            "pageFromIndex": f"{self.pfi}@bidding",
            "sysFlag": "100043016",
            "token": token,
        }
        data = {
            "token": token,
            "pageFromIndex": f"{self.pfi}@bidding",
            "sysFlag": "100043016",
        }
        file_name = os.path.basename(local_file_path)
        with open(local_file_path, "rb") as fh:
            resp = requests.post(
                url,
                headers=headers,
                data=data,
                files={"file_input": (file_name, fh)},
                verify=False,
                timeout=600,
            )
        resp.raise_for_status()
        res_j = json.loads(resp.text)
        if not res_j.get("successful"):
            raise RuntimeError(f"上传接口报错：{res_j.get('resultHint')}")
        rv = res_j.get("resultValue")
        return rv if isinstance(rv, Mapping) else {}

    def set_ntf_attachment(
        self, winbid_ntf_ids: list[Any], attachment_file_path: str, attachment_file_name: str
    ) -> Mapping[str, Any]:
        """注意：接口名本身带拼写 Attachmemt，不可修改。"""
        return self._post(
            "/ecpevabidmgmt/v1/api/sel/winbidLetter/setWinbidLetterAttachmemtFile",
            {
                "winbidNtfIds": winbid_ntf_ids,
                "attachmentFilePath": attachment_file_path,
                "attachmentFileName": attachment_file_name,
            },
            page_type="bidding",
            operation_level=OperationLevel.WRITE,
        )
