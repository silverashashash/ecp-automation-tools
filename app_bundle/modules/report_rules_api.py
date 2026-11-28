from __future__ import annotations

import datetime
import threading
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ecp_tools.integrations.browser import BrowserCryptoSession, SiteBrowserProfile
from shared.desktop_api import DesktopApiClient, SITE_HOSTS

MODULE_META = {
    "name": "report_rules_api",
    "description": "07 ECP/ETP 报表规则设置（ECP 读写待 Windows 现场验证）",
}

router = APIRouter(prefix="/api/v1/report-rules", tags=["report_rules"])

PROJECT_TYPES = {"tender": 1, "non_tender": 3}
ECP_VALIDATION_NOTE = "ECP 报表规则读写待 Windows 现场验证。基准脚本连接 ETP 内网，写入前请核对平均分和各级排序规则，写入后与 ECP 页面逐项比对。"

AVG_RULES = [
    {"code": 130027001, "label": "不去掉最高分最低分"},
    {"code": 130027002, "label": "去掉一个最高分和一个最低分"},
]
AVG_NAMES = {
    130027001: "不去掉最高分最低分",
    130027002: "去掉一个最高分和一个最低分",
    130027003: "倾向排序边界设置",
    130027004: "倾向排序数量设置",
}
RANK_OPTIONS = [
    {"code": 130105001, "label": "总分高"},
    {"code": 130105002, "label": "技术分高"},
    {"code": 130105003, "label": "商务分高"},
    {"code": 130105004, "label": "价格分高"},
    {"code": 130105005, "label": "开标价格低"},
    {"code": 130105006, "label": "投标价格低"},
    {"code": 130105007, "label": "评标价格低"},
]
RANK_KEYS = (
    "firstRankRule",
    "secondRankRule",
    "thirdRankRule",
    "fourthRankRule",
    "fifthRankRule",
    "sixTimesRankRule",
)

_LOCK = threading.Lock()
_SESSIONS: dict[str, dict[str, Any]] = {}
_JOBS: dict[str, dict[str, Any]] = {}


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _extract_bids(response: Any) -> list[dict[str, Any]]:
    rv = response.get("resultValue", {}) if isinstance(response, dict) else {}
    items = rv.get("items", []) if isinstance(rv, dict) else []
    if items and isinstance(items[0], dict) and isinstance(items[0].get("items"), list):
        return items[0]["items"]
    return items if isinstance(items, list) else []


def _get_site_session(request: Request, site: str, environment: str) -> BrowserCryptoSession:
    executor = request.app.state.local_executor
    registry = getattr(request.app.state, "_desktop_sessions", None)
    if registry is None:
        registry = {}
        request.app.state._desktop_sessions = registry
    env = "external" if site == "ecp" else environment
    key = (site, env)
    if key not in registry:
        cfg = executor.config
        port = cfg.ecp_port if site == "ecp" else (cfg.etp_external_port if env == "external" else cfg.etp_internal_port)
        host = SITE_HOSTS[key]
        registry[key] = BrowserCryptoSession(
            SiteBrowserProfile(
                site=site,
                host=host,
                login_url=f"{host}/isc/newlogin.html",
                debug_port=port,
                profile_path=cfg.data_root / "browser" / f"{site}_{env}",
                browser_path=cfg.chrome_path or None,
            )
        )
    return registry[key]


def _ensure_ready(session: BrowserCryptoSession):
    status = session.status()
    if status.state.value == "browser_stopped":
        try:
            session.browser()
            status = session.status()
        except Exception:
            pass
    if status.state.value != "ready":
        raise HTTPException(
            status_code=409,
            detail={"code": "needs_login", "message": status.message or "请先在顶栏打开专用浏览器完成登录"},
        )


class ReadRulesRequest(BaseModel):
    site: str = Field("etp", pattern="^(ecp|etp)$")
    environment: str = Field("external", pattern="^(external|internal)$")
    procurement_type: str = Field("tender", pattern="^(tender|non_tender)$")
    project_code: str = Field(..., min_length=1, max_length=80)


class SubbidTargetRule(BaseModel):
    subbid_id: str
    target_business: int
    target_technical: int
    target_ranks: list[int | None]


class WriteRulesRequest(BaseModel):
    session_id: str
    rules: list[SubbidTargetRule]


@router.get("/options")
def get_options() -> dict[str, Any]:
    return {
        "avg_rules": AVG_RULES,
        "avg_names": AVG_NAMES,
        "rank_options": RANK_OPTIONS,
    }


@router.post("/read")
def read_rules(body: ReadRulesRequest, request: Request) -> dict[str, Any]:
    code = body.project_code.strip()
    env = "external" if body.site == "ecp" else body.environment
    session = _get_site_session(request, body.site, env)
    _ensure_ready(session)

    pfi = PROJECT_TYPES[body.procurement_type]
    api = DesktopApiClient(session, site=body.site, environment=env, pfi=pfi, page_type="evabid_bidding")

    try:
        projects, user_id = api.purprjlistbyuser_with_user(purprj_code=code, pfi=pfi, page_type="evabid_bidding")
        exact = [r for r in projects if str(r.get("purprjCode", "")).strip() == code]
        if exact:
            projects = exact
        if not projects:
            raise ValueError("未找到项目，请检查网站、采购类型、项目编号、权限和当前业务阶段")
        if len(projects) > 1:
            raise ValueError(f"项目编号返回 {len(projects)} 条记录，无法安全自动选择")
        project = dict(projects[0])
        api.setuserpurprj(project["purprjId"], user_id, page_type="evabid_bidding")

        bids = _extract_bids(api.purprjBidTree())
        if not bids:
            raise ValueError("未读取到分标，项目可能尚未进入报表规则设置阶段、采购类型不匹配或账号无权限")
        api.purprjBidTab([b.get("id") for b in bids if b.get("id")])

        third_default = 130105005 if pfi == 1 else 130105007
        rows = []
        raw_rows_by_id: dict[str, dict[str, Any]] = {}
        for bid in bids:
            sid = bid.get("id")
            if not sid:
                continue
            sid_str = str(sid)
            name = str(bid.get("text") or bid.get("name") or sid_str)
            business = dict(api.evaAveScoreRule(sid, is_tech=False))
            technical = dict(api.evaAveScoreRule(sid, is_tech=True))
            ranking = dict(api.totSocreRankRule(sid))
            cur_bus = business.get("aveScoreRuleType")
            cur_tec = technical.get("aveScoreRuleType")
            cur_ranks = [ranking.get(k) for k in RANK_KEYS]
            target_bus = cur_bus if cur_bus in AVG_NAMES else 130027001
            target_tec = cur_tec if cur_tec in AVG_NAMES else 130027001
            default_ranks = [130105001, 130105002, third_default, None, None, None]
            rows.append(
                {
                    "subbid_id": sid_str,
                    "subbid_name": name,
                    "current_business": cur_bus,
                    "current_technical": cur_tec,
                    "current_ranks": cur_ranks,
                    "target_business": target_bus,
                    "target_technical": target_tec,
                    "target_ranks": default_ranks,
                }
            )
            raw_rows_by_id[sid_str] = {
                "subbid_id": sid,
                "subbid_name": name,
                "business_rule": business,
                "technical_rule": technical,
                "ranking_rule": ranking,
            }
    except HTTPException:
        raise
    except Exception as exc:
        msg = str(exc)
        code_err = "needs_login" if any(k in msg for k in ("登录", "token", "cookie", "加密")) else "read_failed"
        raise HTTPException(
            status_code=409 if code_err == "needs_login" else 400,
            detail={"code": code_err, "message": msg},
        ) from exc

    session_id = f"rr_{uuid4().hex[:10]}"
    with _LOCK:
        _SESSIONS[session_id] = {
            "site": body.site,
            "environment": env,
            "pfi": pfi,
            "project_code": code,
            "project_name": str(project.get("purprjName") or code),
            "raw_rows": raw_rows_by_id,
        }
    return {
        "session_id": session_id,
        "site": body.site,
        "environment": env,
        "project_code": code,
        "project_name": str(project.get("purprjName") or code),
        "ecp_warning": body.site == "ecp",
        "validation_note": ECP_VALIDATION_NOTE if body.site == "ecp" else "",
        "rows": rows,
    }


@router.post("/write")
def write_rules(body: WriteRulesRequest, request: Request) -> dict[str, Any]:
    with _LOCK:
        snap = _SESSIONS.get(body.session_id)
    if not snap:
        raise HTTPException(status_code=404, detail="读取会话已过期，请重新点击「1 读取并预检」")

    # 校验所有分标的排序规则合法性（与桌面版一致）
    for item in body.rules:
        ranks = (item.target_ranks + [None] * 6)[:6]
        if not ranks[0]:
            raise HTTPException(status_code=400, detail="每个分标至少必须设置第一排序")
        configured = [v for v in ranks if v]
        if len(configured) != len(set(configured)):
            raise HTTPException(status_code=400, detail="同一分标的排序规则不能重复")
        if any(ranks[i] and not ranks[i - 1] for i in range(1, 6)):
            raise HTTPException(status_code=400, detail="排序规则必须连续设置，中间不能留空")

    session = _get_site_session(request, snap["site"], snap["environment"])
    _ensure_ready(session)
    api = DesktopApiClient(
        session,
        site=snap["site"],
        environment=snap["environment"],
        pfi=snap["pfi"],
        page_type="evabid_bidding",
    )

    job_id = f"rrjob_{uuid4().hex[:10]}"
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "progress": 5,
        "logs": [],
        "error": "",
        "verified_count": 0,
        "total_count": len(body.rules),
    }
    with _LOCK:
        _JOBS[job_id] = job_state

    def log(msg: str) -> None:
        with _LOCK:
            job_state["logs"].insert(0, {"at": _now_str(), "message": msg})
            job_state["logs"] = job_state["logs"][:200]

    def worker() -> None:
        try:
            log(f"预检完成：共 {len(body.rules)} 个分标，按先平均分、后排序顺序写入并逐项回读核验。")
            if snap["site"] == "ecp":
                log(ECP_VALIDATION_NOTE)

            ok = 0
            for idx, target in enumerate(body.rules, 1):
                raw = snap["raw_rows"].get(target.subbid_id)
                if not raw:
                    continue
                sid = raw["subbid_id"]
                name = raw["subbid_name"]
                ranks = (target.target_ranks + [None] * 6)[:6]
                log(f"写入 {idx}/{len(body.rules)}：{name}")

                res_b = api.evaAveScoreRule_upd(raw["business_rule"], is_tech=False, rule_type=target.target_business)
                if not isinstance(res_b, dict) or res_b.get("successful") is False:
                    raise RuntimeError(f"{name} 商务平均分保存失败：{res_b}")
                rv_b = res_b.get("resultValue")
                if isinstance(rv_b, dict) and rv_b.get("processKey"):
                    api.getProgressInfo(str(rv_b["processKey"]))

                res_t = api.evaAveScoreRule_upd(raw["technical_rule"], is_tech=True, rule_type=target.target_technical)
                if not isinstance(res_t, dict) or res_t.get("successful") is False:
                    raise RuntimeError(f"{name} 技术平均分保存失败：{res_t}")
                rv_t = res_t.get("resultValue")
                if isinstance(rv_t, dict) and rv_t.get("processKey"):
                    api.getProgressInfo(str(rv_t["processKey"]))

                res_r = api.totSocreRankRule_upd(raw["ranking_rule"], sid, ranks)
                if not isinstance(res_r, dict) or res_r.get("successful") is False:
                    raise RuntimeError(f"{name} 排序规则保存失败：{res_r}")

                # 写后立即回读核验
                b_after = api.evaAveScoreRule(sid, is_tech=False)
                t_after = api.evaAveScoreRule(sid, is_tech=True)
                r_after = api.totSocreRankRule(sid)
                actual_ranks = [r_after.get(k) for k in RANK_KEYS]
                actual = (b_after.get("aveScoreRuleType"), t_after.get("aveScoreRuleType"), actual_ranks)
                expected = (target.target_business, target.target_technical, ranks)
                if actual != expected:
                    raise RuntimeError(f"{name} 回读核验不一致：期望 {expected}，实际 {actual}")
                ok += 1
                log(f"✅ {name} 写入并回读核验通过")
                with _LOCK:
                    job_state["verified_count"] = ok
                    job_state["progress"] = int(round(idx / max(1, len(body.rules)) * 100))

            with _LOCK:
                job_state["status"] = "succeeded"
                job_state["progress"] = 100
            log(f"全部 {ok} 个分标写入并回读核验完成！")
        except Exception as exc:
            log(f"[失败] {exc}")
            with _LOCK:
                job_state["status"] = "failed"
                job_state["error"] = str(exc)

    threading.Thread(target=worker, name=f"rr-{job_id}", daemon=True).start()
    return {"job_id": job_id, "status": "running"}


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with _LOCK:
        st = _JOBS.get(job_id)
        if not st:
            raise HTTPException(status_code=404, detail="报表规则任务不存在")
        return dict(st)
