from __future__ import annotations

import datetime
import os
import re
import threading
import traceback
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel, Field

from ecp_tools.integrations.browser import BrowserCryptoSession, SiteBrowserProfile
from shared.demand_list_tools import (
    build_validation_rows,
    collect_etp_snapshot,
    consolidate_records,
    ecp_request_code,
    ecp_template_rows,
    ecp_validation_rows,
    load_demand_workbook,
    read_simple_table,
    write_validation_report,
)
from shared.desktop_api import DesktopApiClient, SITE_HOSTS

MODULE_META = {
    "name": "subbid_api",
    "description": "12 ECP 与 ETP 分标分包工具",
}

router = APIRouter(prefix="/api/v1/subbid", tags=["subbid"])

# ── 1:1 常量（来自 12_ETP_分标分配工具_v2.py）──
PROJECT_TYPES = {"tender": 1, "non_tender": 3}

KEY_SUB = "分标名称"
KEY_SUBCODE = "分标编号"
KEY_REQ = "采购申请标识"
KEY_PKG_NAME = "包号"
KEY_PKG_SEQ = "包序"
HEAD = [KEY_SUB, KEY_SUBCODE, KEY_REQ]
HEAD_PKG = [KEY_SUBCODE, KEY_REQ]
ADD_REQ_BATCH = 100

PRICE_MODE_ALL = {
    "单价": 130050001,
    "总价": 130050002,
    "折扣率": 130050003,
    "总价折扣率": 130050004,
    "单价（电商化）": 130050006,
    "折扣率（电商化）": 130050007,
}
PRICE_MODE_NORMAL = ["总价", "单价"]
PRICE_MODE_FRAMEWORK = [
    "单价",
    "总价",
    "折扣率",
    "总价折扣率",
    "单价（电商化）",
    "折扣率（电商化）",
]

ATTACHMENT_OPTIONS = {
    "上传报价文件": 130062004,
    "上传单价分析表（基于采购标准）": 130062001,
    "上传单价分析表（基于招标文件）": 130062002,
    "上传工程量清单": 130062003,
    "不上传": 130062005,
}
ATTACHMENT_FIELD = ("行项目上附件上传要求", "purreqAttachUploadReq", ATTACHMENT_OPTIONS, "上传报价文件")
PKG_FIELDS = [
    ("是否框架采购", "visPurprjFlagPkg", {"否": 100038011, "是": 100038012}, "否"),
    ("报价方式", "priceMode", PRICE_MODE_ALL, "总价"),
    ATTACHMENT_FIELD,
    ("是否允许外币报价", "allowForeignBidFlag", {"否": 100038001, "是": 100038002}, "否"),
    (
        "评标办法",
        "bidEvaluationStatus",
        {"综合评估法": 220163001, "最低评标价法": 220163002, "其它": 220163003},
        "综合评估法",
    ),
]
ECP_PKG_FIELDS = [
    ("报价方式", "priceMode", {**PRICE_MODE_ALL, "其他": 130050005}, "总价"),
    ATTACHMENT_FIELD,
    ("评标办法", "bidEvaluationStatus", {"综合评分法": 130218001, "最低评标价法": 130218002, "其它": 130218003}, "综合评分法"),
]


def _package_config(site: str, selected: dict[str, int | None] | None) -> dict[str, int | None]:
    if site == "etp":
        config = dict(selected or {key: opts[default] for _, key, opts, default in PKG_FIELDS})
        blanks = [label for label, key, *_ in PKG_FIELDS if config.get(key) is None]
        if blanks:
            raise ValueError(f"以下配置项未选择：{blanks}（切换“是否框架采购”后需重新选择“报价方式”）")
        return config
    fields = ECP_PKG_FIELDS
    if selected is None:
        return {key: opts[default] for _, key, opts, default in fields}
    allowed = {key for _, key, _, _ in fields}
    if set(selected) - allowed:
        raise ValueError(f"{site.upper()} 包配置包含其他字段，请重新加载本站点的配置选项。")
    config = {}
    for label, key, opts, _ in fields:
        value = selected.get(key)
        if value not in opts.values():
            raise ValueError(f"请为{site.upper()}选择有效的「{label}」。")
        config[key] = value
    return config

_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_FILES: dict[str, dict[str, Any]] = {}


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _register_file(path: Path, filename: str, kind: str) -> dict[str, Any]:
    file_id = f"sf_{uuid4().hex[:12]}"
    record = {
        "file_id": file_id,
        "filename": filename,
        "path": str(path),
        "kind": kind,
        "download_url": f"/api/v1/subbid/files/{file_id}/download",
    }
    with _LOCK:
        _FILES[file_id] = record
    return {k: v for k, v in record.items() if k != "path"}


def _get_file_path(file_id: str) -> Path:
    with _LOCK:
        rec = _FILES.get(file_id)
    if not rec:
        raise ValueError("所选文件不存在或服务已重启，请重新上传或生成。")
    p = Path(rec["path"])
    if not p.is_file():
        raise ValueError("本地文件已被移动或删除，请重新上传或生成。")
    return p


def _package_sequence(value: Any, field_name: str) -> int | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if field_name == KEY_PKG_NAME:
        matched = re.fullmatch(r"包\s*(\d+)", raw)
        if matched:
            seq = int(matched.group(1))
        elif re.fullmatch(r"\d+(?:\.0+)?", raw):
            seq = int(float(raw))
        else:
            raise ValueError(f"包号「{raw}」应为“包+数字”，例如包1")
    elif re.fullmatch(r"\d+(?:\.0+)?", raw):
        seq = int(float(raw))
    else:
        raise ValueError(f"包序「{raw}」不是正整数")
    if seq < 1:
        raise ValueError(f"{field_name}「{raw}」不是正整数")
    return seq


def _pull_all_purreq(api: DesktopApiClient, purprj_id: Any, req: Any):
    rows, total = api.selectPurreqByPurchase(purprj_id, req=req, page_size=500, page_no=1)
    page = 1
    while len(rows) < total:
        page += 1
        more, _ = api.selectPurreqByPurchase(purprj_id, req=req, page_size=500, page_no=page)
        if not more:
            if api.site == "ecp":
                raise ValueError(f"ECP 采购申请未完整拉取：{len(rows)}/{total}")
            break
        rows.extend(more)
    return rows, total


def _material_request_code(row: dict[str, Any], site: str) -> str:
    value = row.get("provReqUniqueCode")
    return ecp_request_code(value) if site == "ecp" else str(value or "").strip()


def _locate_project(api: DesktopApiClient, project_code: str) -> dict[str, Any]:
    items, _ = api.getPurprjMaitByCondition(project_code)
    hits = [it for it in items if str(it.get("purprjCode", "")).strip() == project_code]
    if not hits:
        raise ValueError(f"未找到采购项目 {project_code}，请检查项目编号与采购类型（招标/非招标）！")
    if len(hits) > 1:
        raise ValueError(f"编号 {project_code} 命中 {len(hits)} 个采购项目，无法自动区分。")
    return dict(hits[0])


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
        if site == "ecp":
            port = cfg.ecp_port
        else:
            port = cfg.etp_external_port if env == "external" else cfg.etp_internal_port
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


class SubbidRunRequest(BaseModel):
    site: str = Field("etp", pattern="^(etp|ecp)$")
    action: str = Field(..., pattern="^(generate|validate_demand|assign|package|config)$")
    environment: str = Field("external", pattern="^(external|internal)$")
    procurement_type: str = Field("tender", pattern="^(tender|non_tender)$")
    project_code: str = Field("", max_length=80)
    source_mode: str = Field("demand", pattern="^(demand|blank)$")
    demand_file_id: str = ""
    material_file_id: str = ""
    dry_run: bool = True
    pkg_config: dict[str, int | None] | None = None


@router.get("/config-options")
def get_config_options(site: Literal["etp", "ecp"] = "etp") -> dict[str, Any]:
    return {
        "site": site,
        "fields": [
            {
                "label": label,
                "field": field,
                "options": [{"label": k, "code": v} for k, v in opts.items()],
                "default_label": default,
                "default_code": opts[default],
            }
            for label, field, opts, default in (ECP_PKG_FIELDS if site == "ecp" else PKG_FIELDS)
        ],
        "price_mode_normal": PRICE_MODE_NORMAL,
        "price_mode_framework": PRICE_MODE_FRAMEWORK,
        "default_config": _package_config(site, None),
    }


@router.post("/upload")
async def upload_excel(
    request: Request,
    kind: str = "demand",
    file: UploadFile = File(...),
) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 或 .xls 表格文件")
    container = request.app.state.container
    target_dir = container.settings.upload_root / "subbid"
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = os.path.basename(file.filename)
    saved_path = target_dir / f"{uuid4().hex[:8]}_{safe_name}"
    content = await file.read(container.settings.max_upload_bytes + 1)
    if len(content) > container.settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="上传文件超过大小限制")
    saved_path.write_bytes(content)
    return _register_file(saved_path, safe_name, kind)


@router.post("/run")
def run_subbid_job(body: SubbidRunRequest, request: Request) -> dict[str, Any]:
    project_code = body.project_code.strip()
    offline_import = body.site == "ecp" and body.action == "generate" and body.source_mode == "demand"
    if not project_code and not offline_import:
        raise HTTPException(status_code=400, detail="请先填写项目编号")

    resolved_env = "external" if body.site == "ecp" else body.environment
    out_dir = request.app.state.container.settings.report_root / "subbid"
    out_dir.mkdir(parents=True, exist_ok=True)

    job_id = f"subbid_{uuid4().hex[:10]}"
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "site": body.site,
        "action": body.action,
        "dry_run": body.dry_run,
        "status": "running",
        "progress": 5,
        "logs": [],
        "error": "",
        "needs_login": False,
        "material_file": None,
        "validation_file": None,
        "summary": {},
        "updated_at": _now_str(),
    }
    with _LOCK:
        _JOBS[job_id] = job_state

    def log(msg: str) -> None:
        with _LOCK:
            job_state["logs"].insert(0, {"at": _now_str(), "message": msg})
            job_state["logs"] = job_state["logs"][:200]
            job_state["updated_at"] = _now_str()

    def set_progress(val: float) -> None:
        with _LOCK:
            job_state["progress"] = max(0, min(100, int(round(val))))
            job_state["updated_at"] = _now_str()

    def worker() -> None:
        try:
            ecp_workbook = body.site == "ecp" and body.action in {"generate", "validate_demand"}
            job_dir = out_dir / job_id
            demands = None
            if ecp_workbook:
                job_dir.mkdir(parents=True)
            if offline_import:
                demands = _load_ecp_demand(body)
                output = []
                for row in demands:
                    values = (row["sub_name"], row["sub_code"], row["req_code"], row["pkg_name"])
                    if any(values):
                        output.append(values)
                material = _save_material_workbook(output, "", job_dir)
                with _LOCK:
                    job_state["material_file"] = material
                    job_state["summary"]["material_rows"] = len(output)
                log(f"已从需求一览表生成标准表，共 {len(output)} 行，开始在线核对。")
                set_progress(30)
                if not project_code:
                    raise ValueError("请填写项目编号后点击「仅校验需求一览表」。")

            # 确认本机专用浏览器已登录
            session = _get_site_session(request, body.site, resolved_env)
            status = session.status()
            if status.state.value == "browser_stopped":
                try:
                    session.browser()
                    status = session.status()
                except Exception:
                    pass
            if status.state.value != "ready":
                site_label = "ECP" if body.site == "ecp" else "ETP"
                message = status.message or f"{site_label} 专用浏览器未登录，请先在顶栏点击登录。"
                if offline_import:
                    message = f"标准表已生成，可下载。ECP 在线核对未完成。{message}"
                with _LOCK:
                    job_state["status"] = "needs_login"
                    job_state["needs_login"] = True
                    job_state["error"] = message
                log(f"启动中止：{job_state['error']}")
                return

            pfi = PROJECT_TYPES[body.procurement_type]
            api = DesktopApiClient(
                session,
                site=body.site,
                environment=resolved_env,
                pfi=pfi,
                page_type="bidding",
                decrypt_timeout_seconds=300 if ecp_workbook else 60,
            )

            if ecp_workbook:
                _run_ecp_workbook(api, body, project_code, job_dir, job_state, log, set_progress, demands)
            elif body.action == "generate":
                _run_generate(api, body, project_code, out_dir, job_state, log, set_progress)
            elif body.action == "validate_demand":
                _run_validate_demand(api, body, project_code, out_dir, job_state, log, set_progress)
            elif body.action == "assign":
                _run_assign(api, body, project_code, job_state, log, set_progress)
            elif body.action == "package":
                _run_package(api, body, project_code, job_state, log, set_progress)
            elif body.action == "config":
                _run_config(api, body, project_code, job_state, log, set_progress)

            with _LOCK:
                if job_state["status"] == "running":
                    job_state["status"] = "succeeded"
                    job_state["progress"] = 100
        except Exception as exc:
            msg = str(exc)
            if offline_import and job_state["material_file"]:
                msg = f"标准表已生成，可下载。ECP 在线核对失败。{msg}"
            needs_login = any(k in msg for k in ("登录", "token", "cookie", "加密", "浏览器"))
            log(f"[异常] {msg}")
            with _LOCK:
                job_state["status"] = "needs_login" if needs_login else "failed"
                job_state["needs_login"] = needs_login
                job_state["error"] = msg
                job_state["updated_at"] = _now_str()

    threading.Thread(target=worker, name=f"subbid-{job_id}", daemon=True).start()
    return {"job_id": job_id, "status": "running"}


def _save_material_workbook(output_rows, project_code: str, out_dir: Path):
    wb = Workbook()
    ws = wb.active
    ws.title = "物料分标分包"
    headers = [KEY_SUB, KEY_SUBCODE, KEY_REQ, KEY_PKG_NAME]
    fill = PatternFill("solid", fgColor="3A9B8F")
    for col, header in enumerate(headers, 1):
        cell = ws.cell(1, col, header)
        cell.fill = fill
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center")
    for row_index, values in enumerate(output_rows, 2):
        for col_index, value in enumerate(values, 1):
            cell = ws.cell(row_index, col_index, value)
            cell.number_format = "@"
    for col_letter, width in {"A": 28, "B": 30, "C": 26, "D": 10}.items():
        ws.column_dimensions[col_letter].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:D{len(output_rows) + 1}"

    out_path = out_dir / (f"物料分标分包_{project_code}.xlsx" if project_code else "物料分标分包.xlsx")
    wb.save(out_path)
    wb.close()

    return _register_file(out_path, out_path.name, "material")


def _load_ecp_demand(body):
    if not body.demand_file_id:
        raise ValueError("请先上传需求一览表。")
    rows, _, _ = load_demand_workbook(str(_get_file_path(body.demand_file_id)), site="ecp")
    return rows


def _run_ecp_workbook(api, body, project_code, out_dir, job_state, log, set_progress, demands):
    project = _locate_project(api, project_code)
    project_id = project["purprjId"]
    subbids = api.selectByPurchase(project_id)
    if not subbids:
        raise ValueError("该 ECP 项目尚未创建分标。")
    materials, total = _pull_all_purreq(api, project_id, req=subbids[0]["subbidId"])
    log(f"已读取 ECP 项目 {project_code} 的 {len(subbids)} 个分标和 {total} 条采购申请。")
    set_progress(55)

    with _LOCK:
        job_state["summary"].update(subbid_count=len(subbids), project_name=project.get("purprjName"))
    if body.action == "generate" and demands is None:
        output = ecp_template_rows(materials, subbids)
        material_file = _save_material_workbook(output, project_code, out_dir)
        with _LOCK:
            job_state["material_file"] = material_file
            job_state["summary"]["material_rows"] = len(output)
        log(f"已生成 ECP 物料分标分包表，共 {len(output)} 行。")
    if body.action == "validate_demand":
        demands = _load_ecp_demand(body)
    if demands is not None:
        rows = ecp_validation_rows(demands, materials, subbids)
        path = Path(write_validation_report(rows, project_code, str(out_dir), site="ecp"))
        report = _register_file(path, path.name, "validation")
        counts = defaultdict(int)
        for row in rows:
            counts[row["总体核对结果"]] += 1
        with _LOCK:
            job_state["validation_file"] = report
            job_state["summary"].update(validation_rows=len(rows), validation_counts=dict(counts))
        log(f"ECP 需求一览表核对完成：{'，'.join(f'{name} {count}' for name, count in counts.items())}")
    set_progress(100)


def _run_generate(api, body: SubbidRunRequest, project_code: str, out_dir: Path, job_state, log, set_progress):
    demand_path = ""
    if body.source_mode == "demand":
        if not body.demand_file_id:
            raise ValueError("请选择需求一览表，或切换为“不导入，生成空白待填表”。")
        demand_path = str(_get_file_path(body.demand_file_id))

    project = _locate_project(api, project_code)
    purprj_id = project["purprjId"]
    log(f"项目已定位：{project.get('purprjName', project_code)}")
    subs = api.selectByPurchase(purprj_id)
    sub_map = {
        str(s.get("subbidId")): (
            str(s.get("subbidName") or "").strip(),
            str(s.get("subbidCode") or "").strip(),
        )
        for s in subs
        if s.get("subbidId") is not None
    }
    req_view = subs[0]["subbidId"] if subs else -1
    material_rows, total = _pull_all_purreq(api, purprj_id, req=req_view)
    log(f"已拉取项目物料 {len(material_rows)}/{total} 条。")
    set_progress(35)

    grouped: dict[str, list[dict[str, Any]]] = {}
    skipped = 0
    for row in material_rows:
        req_code = str(row.get("provReqUniqueCode") or "").strip()
        if not req_code:
            skipped += 1
            continue
        grouped.setdefault(req_code, []).append(dict(row))

    demand_by_req = None
    if demand_path:
        demand_records, demand_sheets, _ = load_demand_workbook(demand_path)
        demand_by_req, demand_conflicts, missing_req = consolidate_records(demand_records)
        log(f"需求一览表已识别：{'、'.join(demand_sheets)}，有效采购申请 {len(demand_by_req)} 条。")
        if missing_req:
            log(f"[提醒] 需求一览表有 {len(missing_req)} 行未填采购申请标识，已忽略。")
        if demand_conflicts:
            samples = [f"{c}({'、'.join(sorted(f))})" for c, f in list(demand_conflicts.items())[:5]]
            raise ValueError(f"需求一览表有 {len(demand_conflicts)} 个采购申请标识存在重复冲突：{samples}")

    output_rows = []
    ambiguous = 0
    matched = 0
    unmatched_etp = []
    for req_code, same_code_rows in grouped.items():
        pkg_name = ""
        if demand_by_req is not None:
            demand = demand_by_req.get(req_code)
            if demand:
                sub_name, sub_code, pkg_name = demand["sub_name"], demand["sub_code"], demand["pkg_name"]
                matched += 1
            else:
                sub_name = sub_code = ""
                unmatched_etp.append(req_code)
        else:
            assigned_ids = {
                str(r.get("subbidId")) for r in same_code_rows if r.get("subbidId") not in (None, "")
            }
            sub_name = sub_code = ""
            if len(assigned_ids) == 1:
                cid = next(iter(assigned_ids))
                sub_name, sub_code = sub_map.get(cid, ("", ""))
                if not sub_name:
                    sub_name = str(same_code_rows[0].get("subbidName") or "").strip()
            elif len(assigned_ids) > 1:
                ambiguous += 1
        output_rows.append((sub_name, sub_code, req_code, pkg_name))

    if not output_rows:
        raise ValueError("该项目没有可生成的物料数据。")
    output_rows.sort(key=lambda row: (not bool(row[1] or row[0]), row[1], row[0], row[2]))

    mat_file = _save_material_workbook(output_rows, project_code, out_dir)
    with _LOCK:
        job_state["material_file"] = mat_file
        job_state["summary"]["project_name"] = project.get("purprjName", project_code)
        job_state["summary"]["material_rows"] = len(output_rows)
        job_state["summary"]["subbid_count"] = len(subs)
    log(f"物料分标表已生成：{mat_file['filename']}（共 {len(output_rows)} 条）")
    if skipped:
        log(f"[提醒] {skipped} 条系统物料没有网省采购申请号，未写入表格。")
    if ambiguous:
        log(f"[提醒] {ambiguous} 个采购申请标识存在多个当前分标，分标列已留空供人工确认。")
    if demand_by_req is not None:
        demand_only = sorted(set(demand_by_req) - set(grouped))
        log(
            f"需求一览表匹配完成：成功 {matched} 条，ETP未在需求表找到 {len(unmatched_etp)} 条，"
            f"需求表未在ETP找到 {len(demand_only)} 条。"
        )
        set_progress(60)
        log("物料分标表已生成，正在自动执行需求一览表只读校验…")
        _run_validate_demand(api, body, project_code, out_dir, job_state, log, set_progress, demand_path=demand_path)


def _run_validate_demand(
    api, body: SubbidRunRequest, project_code: str, out_dir: Path, job_state, log, set_progress, demand_path: str = ""
):
    path = demand_path or (str(_get_file_path(body.demand_file_id)) if body.demand_file_id else "")
    if not path:
        raise ValueError("请先上传需求一览表！")
    demand_records, demand_sheets, recognized_fields = load_demand_workbook(path)
    demand_by_req, conflicts, missing_req = consolidate_records(demand_records)
    log(f"需求一览表已识别：{'、'.join(demand_sheets)}，正在读取 ETP 分标与分包现状…")
    snapshot = collect_etp_snapshot(api, project_code, include_packages=True, log=log)
    if snapshot["spec_keys"]:
        log(f"ETP 技术规范书字段已识别：{'、'.join(snapshot['spec_keys'])}")
    else:
        log("[提醒] ETP 当前接口未返回可识别的技术规范书编码字段，报告会明确标记无法校验。")
    report_rows, counts, _ = build_validation_rows(
        demand_by_req, conflicts, missing_req, recognized_fields, snapshot
    )
    report_path = Path(write_validation_report(report_rows, project_code, out_dir=str(out_dir)))
    val_file = _register_file(report_path, report_path.name, "validation")
    with _LOCK:
        job_state["validation_file"] = val_file
        job_state["summary"]["validation_counts"] = counts
        job_state["summary"]["validation_rows"] = len(report_rows)
    summary = "｜".join(f"{k} {v}" for k, v in sorted(counts.items()))
    log(f"需求一览表校验完成：{summary}")
    set_progress(100)


def _run_assign(api: DesktopApiClient, body: SubbidRunRequest, project_code: str, job_state, log, set_progress):
    tag = "【预检】" if body.dry_run else ""
    log(f"{tag}启动 3 · 分标分配！")
    if not body.material_file_id:
        raise ValueError("请先生成或上传物料分标表！")
    mat_path = str(_get_file_path(body.material_file_id))

    project = _locate_project(api, project_code)
    purprj_id = project["purprjId"]
    log(f"项目已定位：{project.get('purprjName', project_code)}（purprjId={purprj_id}）")

    headers, rows = read_simple_table(mat_path, site=body.site)
    for col in HEAD:
        if col not in headers:
            raise ValueError(f"Excel 缺少必要列「{col}」（需要：{'、'.join(HEAD)}）")
    excel_rows = [
        (r.get(KEY_SUB, "").strip(), r.get(KEY_SUBCODE, "").strip(), r.get(KEY_REQ, "").strip())
        for r in rows
        if r.get(KEY_SUB, "").strip() and r.get(KEY_REQ, "").strip()
    ]
    log(f"读取物料分标表成功：共 {len(rows)} 行，有效 {len(excel_rows)} 行。")
    if not excel_rows:
        raise ValueError("Excel 中没有有效数据行（分标名称、采购申请标识不能为空）。")

    req2sub: dict[str, str] = {}
    sub2code: dict[str, set[str]] = defaultdict(set)
    conflict = False
    for sub, sub_code, req_code in excel_rows:
        if req_code in req2sub and req2sub[req_code] != sub:
            log(f"[Excel错误] 申请标识 {req_code} 同时指向「{req2sub[req_code]}」和「{sub}」两个分标！")
            conflict = True
        req2sub[req_code] = sub
        if sub_code:
            sub2code[sub].add(sub_code)
    if conflict:
        raise ValueError("Excel 中存在冲突行，本次不执行。")

    subs = api.getSubFromPrj(purprj_id)
    log(f"系统中共 {len(subs)} 个分标。")
    name_cnt: dict[str, int] = defaultdict(int)
    for s in subs:
        name_cnt[str(s["subbidName"]).strip()] += 1
    name2id = {str(s["subbidName"]).strip(): s["subbidId"] for s in subs}
    need_subs = sorted({sub for sub, _, _ in excel_rows})
    missing_subs = [n for n in need_subs if n not in name2id]
    dup_subs = [n for n in need_subs if name_cnt.get(n, 0) > 1]
    if missing_subs:
        log(f"[错误] 以下分标名称在系统不存在（共{len(missing_subs)}个）：{missing_subs}")
    if dup_subs:
        log(f"[错误] 以下分标名称在系统重名，无法按名称匹配：{dup_subs}")
    if missing_subs or dup_subs:
        raise ValueError("分标匹配未通过，本次不执行。")

    any_subbid = name2id[need_subs[0]]
    all_rows, total = _pull_all_purreq(api, purprj_id, req=any_subbid)
    log(f"拉取项目物资 {len(all_rows)}/{total} 条。")
    state: dict[str, list[tuple[Any, Any, Any]]] = defaultdict(list)
    for r in all_rows:
        code = _material_request_code(r, body.site)
        if code:
            state[code].append((r["purreqId"], r.get("subbidId"), r.get("subbidName")))

    plan: dict[Any, list[Any]] = defaultdict(list)
    plan_detail: dict[Any, tuple[str, str, Any]] = {}
    n_ok = n_done = n_conflict = n_notfound = 0
    for sub, _, req_code in excel_rows:
        target_id = name2id[sub]
        mats = state.get(req_code)
        if not mats:
            log(f"[未找到] 申请标识 {req_code}：系统物资列表中不存在")
            n_notfound += 1
            continue
        for purreq_id, cur_id, cur_name in mats:
            if cur_id == target_id:
                n_done += 1
            elif cur_id:
                log(f"[冲突] {req_code}：已分配在「{cur_name}」，Excel 要求「{sub}」。工具不做改分。")
                n_conflict += 1
            else:
                plan[target_id].append(purreq_id)
                plan_detail[purreq_id] = (req_code, sub, target_id)
                n_ok += 1

    log(f"── 预检结果：待分配 {n_ok}｜已分好(跳过) {n_done}｜冲突 {n_conflict}｜未找到 {n_notfound} ──")
    with _LOCK:
        job_state["summary"] = {
            "to_assign": n_ok,
            "already_done": n_done,
            "conflict": n_conflict,
            "not_found": n_notfound,
        }
    if body.dry_run:
        log("【预检】完成，未做任何写入。确认无误后点击「确认分配」正式执行。")
        return
    if not plan:
        log("没有需要分配的物料，结束。")
        return

    groups = sorted(plan.items(), key=lambda kv: str(kv[0]))
    id2name = {v: k for k, v in name2id.items()}
    for gi, (subbid_id, req_ids) in enumerate(groups, 1):
        sub_name = id2name.get(subbid_id, subbid_id)
        for i in range(0, len(req_ids), ADD_REQ_BATCH):
            chunk = req_ids[i : i + ADD_REQ_BATCH]
            res = api.addReq(subbid_id, chunk)
            rv = res.get("resultValue") or {}
            ok = bool(res.get("successful")) and (rv.get("flag") is True or "分配成功" in str(rv))
            if ok:
                log(f"[写入] 「{sub_name}」← {len(chunk)} 条物料：分配成功")
            else:
                log(f"[失败] 「{sub_name}」：hint={res.get('resultHint')} rv={rv}")
        set_progress(gi / len(groups) * 90)

    log("写入完毕，正在读回核实…")
    all_rows2, _ = _pull_all_purreq(api, purprj_id, req=any_subbid)
    actual = {r["purreqId"]: r.get("subbidId") for r in all_rows2}
    ok_cnt = fail_cnt = 0
    for purreq_id, (req_code, sub, target_id) in plan_detail.items():
        if actual.get(purreq_id) == target_id:
            ok_cnt += 1
        else:
            fail_cnt += 1
            log(f"[核实失败] {req_code} → 「{sub}」：读回 subbidId={actual.get(purreq_id)}")
    with _LOCK:
        job_state["summary"].update({"verified_ok": ok_cnt, "verified_fail": fail_cnt})
    log(f"完成！读回核实：成功 {ok_cnt} 条，失败 {fail_cnt} 条。")


def _run_package(api: DesktopApiClient, body: SubbidRunRequest, project_code: str, job_state, log, set_progress):
    tag = "【预检】" if body.dry_run else ""
    log(f"{tag}启动 4 · 自动分包！")
    if not body.material_file_id:
        raise ValueError("请先生成或上传物料分标表！")
    mat_path = str(_get_file_path(body.material_file_id))

    project = _locate_project(api, project_code)
    purprj_id = project["purprjId"]
    log(f"项目已定位：{project.get('purprjName', project_code)}")

    headers, rows = read_simple_table(mat_path, site=body.site)
    for col in HEAD_PKG:
        if col not in headers:
            raise ValueError(f"Excel 缺少必要列「{col}」")
    if KEY_PKG_NAME not in headers and KEY_PKG_SEQ not in headers:
        raise ValueError(f"Excel 缺少「{KEY_PKG_NAME}」列（旧版「{KEY_PKG_SEQ}」列也可兼容）")

    bad = conflict = 0
    seen: dict[str, tuple[str, int]] = {}
    for row_number, r in enumerate(rows, 2):
        sub_code = r.get(KEY_SUBCODE, "").strip()
        req_code = r.get(KEY_REQ, "").strip()
        pkg_name_s = r.get(KEY_PKG_NAME, "").strip()
        legacy_seq_s = r.get(KEY_PKG_SEQ, "").strip()
        if not (sub_code and req_code and (pkg_name_s or legacy_seq_s)):
            if body.site == "ecp" and any((sub_code, req_code, pkg_name_s, legacy_seq_s)):
                raise ValueError(f"第 {row_number} 行缺少分标编号、采购申请标识或包号。")
            continue
        try:
            name_seq = _package_sequence(pkg_name_s, KEY_PKG_NAME)
            legacy_seq = _package_sequence(legacy_seq_s, KEY_PKG_SEQ)
            if name_seq is not None and legacy_seq is not None and name_seq != legacy_seq:
                raise ValueError(f"包号「{pkg_name_s}」与包序「{legacy_seq_s}」不一致")
            seq = name_seq if name_seq is not None else legacy_seq
            assert seq is not None
        except ValueError as exc:
            log(f"[Excel错误] 申请标识 {req_code}：{exc}")
            bad += 1
            continue
        val = (sub_code, seq)
        if req_code in seen and seen[req_code] != val:
            log(f"[Excel错误] 申请标识 {req_code} 同时指向 {seen[req_code]} 和 {val} 两个包！")
            conflict += 1
        seen[req_code] = val
    if bad or conflict:
        raise ValueError("Excel 中存在包号错误或冲突行，本次不执行。")
    if not seen:
        raise ValueError("Excel 中没有有效分包数据行。")

    subs = api.selectByPurchase(purprj_id)
    code2sub = {str(s["subbidCode"]).strip(): s for s in subs}
    groups: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for req_code, (sub_code, seq) in seen.items():
        groups[sub_code].append((req_code, seq))
    missing = [c for c in sorted(groups) if c not in code2sub]
    if missing:
        raise ValueError(f"以下分标编号在系统中不存在：{missing}")

    # 写入前全局硬校验：包号不连续，整次拦截、零写入
    discontinuous = False
    for sub_code, mats in sorted(groups.items()):
        used_seqs = sorted({seq for _, seq in mats})
        target_cnt = max(used_seqs)
        missing_seqs = sorted(set(range(1, target_cnt + 1)) - set(used_seqs))
        if missing_seqs:
            sub_name = code2sub[sub_code]["subbidName"]
            missing_names = "、".join(f"包{seq}" for seq in missing_seqs)
            log(f"[全局拦截] 分标「{sub_name}」的包号不连续，缺少：{missing_names}")
            discontinuous = True
    if discontinuous:
        raise ValueError("包号连续性检查未通过，已整次拦截，零分包写入！")

    stat: dict[str, Any] = {"assign": 0, "done": 0, "conflict": 0, "notready": []}
    n_grp = len(groups)
    write_ratio = 100 if body.dry_run else 60
    for gi, (sub_code, mats) in enumerate(sorted(groups.items()), 1):
        s = code2sub[sub_code]
        subbid_id, sub_name = s["subbidId"], s["subbidName"]
        target_cnt = max(seq for _, seq in mats)
        items2, _ = api.selectPurreqInfo(subbid_id, index=2)
        cur: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for it in items2:
            c = _material_request_code(it, body.site)
            if c:
                cur[c].append(it)
        absent = [rc for rc, _ in mats if rc not in cur]
        if absent:
            log(f"[未就绪] 「{sub_name}」({sub_code})：{len(absent)} 条物料尚未分进该分标，本分标跳过。")
            stat["notready"].append(sub_code)
            set_progress(gi / n_grp * write_ratio)
            continue

        tree = api.selectBidpkgTree(subbid_id)
        nodes = (tree.get("bBidpkgTreeVoList") or [{}])[0].get("items") or []
        pkg_map = {str(n["text"]).split("(")[0].strip(): n["id"] for n in nodes}
        if len(pkg_map) > target_cnt:
            log(f"[提醒] 「{sub_name}」系统已有 {len(pkg_map)} 个包，高于最大包序 {target_cnt}，不会删除多余包。")
        need_add = max(0, target_cnt - len(pkg_map))

        todo: dict[str, list[Any]] = defaultdict(list)
        for rc, seq in mats:
            pkg_name = f"包{seq}"
            for it in cur[rc]:
                cur_pkg = str(it.get("bidpkgName") or "").strip()
                if cur_pkg == pkg_name:
                    stat["done"] += 1
                elif cur_pkg:
                    log(f"[冲突] {rc}：已在「{cur_pkg}」，Excel 要求「{pkg_name}」，不做移包。")
                    stat["conflict"] += 1
                else:
                    todo[pkg_name].append(it["purreqId"])
                    stat["assign"] += 1

        if body.dry_run:
            log(f"[预检] 「{sub_name}」：目标 {target_cnt} 包（现有 {len(pkg_map)}，需新增 {need_add}），待装 {sum(len(v) for v in todo.values())} 条")
            set_progress(gi / n_grp * write_ratio)
            continue
        if not todo and not need_add:
            set_progress(gi / n_grp * write_ratio)
            continue

        if need_add:
            res = api.addBidPkg(subbid_id, need_add)
            if not res.get("successful"):
                log(f"[失败] 「{sub_name}」建包失败：{res.get('resultHint')}，本分标跳过。")
                set_progress(gi / n_grp * write_ratio)
                continue
            tree = api.selectBidpkgTree(subbid_id)
            nodes = (tree.get("bBidpkgTreeVoList") or [{}])[0].get("items") or []
            pkg_map = {str(n["text"]).split("(")[0].strip(): n["id"] for n in nodes}
            log(f"[建包] 「{sub_name}」新增 {need_add} 个包 → 现有：{sorted(pkg_map)}")

        for pkg_name in sorted(todo):
            if pkg_name not in pkg_map:
                log(f"[失败] 「{sub_name}」建包后仍缺 {pkg_name}")
                continue
            ids = todo[pkg_name]
            res = api.addMat(pkg_map[pkg_name], ids, subbid_id, purprj_id)
            if res.get("successful"):
                log(f"[装包] 「{sub_name}」{pkg_name} ← {len(ids)} 条物料")
                api.updatePredictedPurAmount(pkg_map[pkg_name], ids, subbid_id, purprj_id)
            else:
                log(f"[失败] 「{sub_name}」{pkg_name}：{res.get('resultHint')}")
        set_progress(gi / n_grp * write_ratio)

    with _LOCK:
        job_state["summary"] = {
            "to_pack": stat["assign"],
            "already_done": stat["done"],
            "conflict": stat["conflict"],
            "not_ready_subbids": len(stat["notready"]),
        }
    if body.dry_run:
        log("【预检】完成，未做任何写入。")
        return

    log("写入完毕，正在读回核实…")
    ok_cnt = fail_cnt = 0
    for gi, (sub_code, mats) in enumerate(sorted(groups.items()), 1):
        if sub_code in stat["notready"]:
            continue
        s = code2sub[sub_code]
        items2, _ = api.selectPurreqInfo(s["subbidId"], index=2)
        got: dict[str, set[str]] = defaultdict(set)
        for it in items2:
            c = _material_request_code(it, body.site)
            if c:
                got[c].add(str(it.get("bidpkgName") or "").strip())
        for rc, seq in mats:
            want = f"包{seq}"
            if want in got.get(rc, set()):
                ok_cnt += 1
            else:
                fail_cnt += 1
                log(f"[核实失败] {rc} → {want}：读回归属 {sorted(got.get(rc, []))}")
        set_progress(60 + gi / n_grp * 40)
    with _LOCK:
        job_state["summary"].update({"verified_ok": ok_cnt, "verified_fail": fail_cnt})
    log(f"完成！读回核实：成功 {ok_cnt} 条，失败 {fail_cnt} 条。")


def _ecp_package_key(package):
    for field in ("bidpkgId", "bidPkgId"):
        value = package.get(field)
        if value is not None and value != "":
            return ("id", str(value))
    return ("name", str(package.get("bidpkgName") or ""))


def _verify_ecp_package_config(expected, returned, config, sub_name, log):
    if not isinstance(returned, list) or not returned:
        log(f"[核实失败] 「{sub_name}」应回读 {len(expected)} 个包，未收到有效明细。")
        return 0, len(expected)
    by_key = defaultdict(list)
    for package in returned:
        if isinstance(package, dict):
            by_key[_ecp_package_key(package)].append(package)
    ok = 0
    for before in expected:
        key = _ecp_package_key(before)
        matches = by_key.pop(key, [])
        label = before.get("bidpkgName") or key[1]
        if len(matches) != 1:
            log(f"[核实失败] 「{sub_name}」{label} 应有 1 条回读明细，实际 {len(matches)} 条。")
            continue
        actual = matches[0]
        mismatch = {key: actual.get(key) for key, value in config.items() if actual.get(key) != value}
        if mismatch:
            log(f"[核实失败] 「{sub_name}」{label} 配置不符：{mismatch}")
            continue
        ok += 1
    return ok, len(expected) - ok


def _run_config(api: DesktopApiClient, body: SubbidRunRequest, project_code: str, job_state, log, set_progress):
    tag = "【预检】" if body.dry_run else ""
    cfg = _package_config(body.site, body.pkg_config)
    log(f"{tag}启动 5 · 配置包！")
    if not body.material_file_id:
        raise ValueError("请先生成或上传物料分标表！")
    mat_path = str(_get_file_path(body.material_file_id))

    project = _locate_project(api, project_code)
    purprj_id = project["purprjId"]
    headers, rows = read_simple_table(mat_path, site=body.site)
    if KEY_SUBCODE not in headers:
        raise ValueError(f"Excel 缺少必要列「{KEY_SUBCODE}」")
    need = sorted({r.get(KEY_SUBCODE, "").strip() for r in rows if r.get(KEY_SUBCODE, "").strip()})
    if not need:
        raise ValueError("Excel「分标编号」列没有数据。")

    subs = api.selectByPurchase(purprj_id)
    code2sub = {str(s["subbidCode"]).strip(): s for s in subs}
    missing = [c for c in need if c not in code2sub]
    if missing:
        raise ValueError(f"以下分标编号在系统中不存在：{missing}")

    n_pkg = n_ok = 0
    nopkg = []
    plan = {}
    write_ratio = 100 if body.dry_run else 70
    for gi, sub_code in enumerate(need, 1):
        s = code2sub[sub_code]
        subbid_id, sub_name = s["subbidId"], s["subbidName"]
        rv = api.getBidPkgDetailBySubbid(subbid_id)
        vos = rv.get("item") or []
        if not vos:
            log(f"[未建包] 「{sub_name}」({sub_code})：还没有包，跳过。")
            nopkg.append(sub_code)
            set_progress(gi / len(need) * write_ratio)
            continue
        n_pkg += len(vos)
        fix = [v["bidpkgName"] for v in vos if any(v.get(k) != val for k, val in cfg.items())]
        n_ok += len(vos) - len(fix)
        if fix:
            plan[sub_code] = (subbid_id, sub_name, vos, rv.get("bidpkgExcdLimNoteMode") or 130060003, fix)
            if body.dry_run:
                log(f"[预检] 「{sub_name}」：{len(vos)} 个包，待配置 {fix}")
        set_progress(gi / len(need) * write_ratio)

    with _LOCK:
        job_state["summary"] = {
            "total_pkgs": n_pkg,
            "to_config": n_pkg - n_ok,
            "already_ok": n_ok,
            "no_pkg_subbids": len(nopkg),
        }
    if body.dry_run:
        log(f"【预检】完成：共 {n_pkg} 个包｜待配置 {n_pkg - n_ok}｜已配置 {n_ok}｜未建包分标 {len(nopkg)} 个。")
        return
    if not plan:
        if body.site == "ecp" and nopkg:
            raise RuntimeError(f"ECP 包配置未完成，以下分标未建包：{', '.join(nopkg)}")
        log(f"所有包均已达标（共 {n_pkg} 个），无需写入。")
        return

    save_failures = 0
    for sub_code, (subbid_id, sub_name, vos, excd, fix) in sorted(plan.items()):
        new_vos = [dict(v, **cfg) for v in vos]
        try:
            res = api.saveBidPkgSetUp(subbid_id, new_vos, excd)
        except Exception as exc:
            if body.site != "ecp":
                raise
            save_failures += 1
            log(f"[失败] 「{sub_name}」包配置保存异常：{exc}")
            continue
        saved = res.get("successful")
        if body.site == "ecp":
            saved = saved is True
        if saved:
            log(f"[配置] 「{sub_name}」{len(vos)} 个包已保存（原待改：{fix}）")
        else:
            save_failures += 1
            log(f"[失败] 「{sub_name}」：{res.get('resultHint')}")

    log("写入完毕，正在读回核实…")
    ok_cnt = fail_cnt = 0
    for gi, (sub_code, (subbid_id, sub_name, expected, _, _)) in enumerate(sorted(plan.items()), 1):
        try:
            rv = api.getBidPkgDetailBySubbid(subbid_id)
        except Exception as exc:
            if body.site != "ecp":
                raise
            fail_cnt += len(expected)
            log(f"[核实失败] 「{sub_name}」{len(expected)} 个包未能回读：{exc}")
            continue
        if body.site == "ecp":
            ok, failed = _verify_ecp_package_config(expected, rv.get("item"), cfg, sub_name, log)
            ok_cnt += ok
            fail_cnt += failed
            set_progress(70 + gi / len(plan) * 30)
            continue
        for v in rv.get("item") or []:
            bad_fields = {k: v.get(k) for k, val in cfg.items() if v.get(k) != val}
            if bad_fields:
                fail_cnt += 1
                log(f"[核实失败] 「{sub_name}」{v.get('bidpkgName')}：{bad_fields}")
            else:
                ok_cnt += 1
        set_progress(70 + gi / len(plan) * 30)
    with _LOCK:
        job_state["summary"].update({"verified_ok": ok_cnt, "verified_fail": fail_cnt})
        if body.site == "ecp":
            job_state["summary"]["save_failed_subbids"] = save_failures
    if body.site == "ecp" and (save_failures or fail_cnt or nopkg):
        raise RuntimeError(
            f"ECP 包配置未完成：{save_failures} 个分标保存失败，{fail_cnt} 个包核实失败，"
            f"{len(nopkg)} 个分标未建包，{ok_cnt} 个包已核实。"
        )
    log(f"完成！读回核实：达标 {ok_cnt} 个包，未达标 {fail_cnt} 个。")


@router.get("/jobs/{job_id}")
def get_subbid_job(job_id: str) -> dict[str, Any]:
    with _LOCK:
        state = _JOBS.get(job_id)
        if state is None:
            raise HTTPException(status_code=404, detail="分标分包任务不存在")
        return dict(state)


@router.get("/files/{file_id}/download")
def download_subbid_file(file_id: str):
    with _LOCK:
        rec = _FILES.get(file_id)
    if not rec or not Path(rec["path"]).is_file():
        raise HTTPException(status_code=404, detail="文件不存在或已被清理")
    return FileResponse(
        path=rec["path"],
        filename=rec["filename"],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
