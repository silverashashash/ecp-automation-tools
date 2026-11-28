from __future__ import annotations

import datetime
import os
import threading
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel, Field

from ecp_tools.integrations.browser import BrowserCryptoSession, SiteBrowserProfile
from shared.demand_list_tools import read_simple_table
from shared.desktop_api import DesktopApiClient, SITE_HOSTS

MODULE_META = {
    "name": "notice_upload_api",
    "description": "11 ETP/ECP 中标通知书附件上传（生成映射表、批量 multipart 上传关联与回查核实）",
}

router = APIRouter(prefix="/api/v1/notice-upload", tags=["notice_upload"])

STATUS_GENERATED = 130173002
STATUS_NAMES = {
    130173001: "未生成",
    130173002: "已生成",
    130173006: "已下发",
}
PROJECT_TYPES = {"tender": 1, "non_tender": 3}

KEY_SUBBID = "分标名称"
KEY_PKG = "分包名称"
KEY_FILE = "附件文件路径"

_LOCK = threading.Lock()
_FILES: dict[str, dict[str, Any]] = {}
_JOBS: dict[str, dict[str, Any]] = {}


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _register_file(path: Path, filename: str) -> dict[str, Any]:
    fid = f"nf_{uuid4().hex[:12]}"
    rec = {
        "file_id": fid,
        "filename": filename,
        "path": str(path),
        "download_url": f"/api/v1/notice-upload/files/{fid}/download",
    }
    with _LOCK:
        _FILES[fid] = rec
    return {k: v for k, v in rec.items() if k != "path"}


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


class NoticeQueryRequest(BaseModel):
    site: str = Field("etp", pattern="^(ecp|etp)$")
    environment: str = Field("external", pattern="^(external|internal)$")
    procurement_type: str = Field("tender", pattern="^(tender|non_tender)$")
    project_code: str = Field(..., min_length=1, max_length=80)


@router.post("/generate-template")
def generate_template(body: NoticeQueryRequest, request: Request) -> dict[str, Any]:
    code = body.project_code.strip()
    env = "external" if body.site == "ecp" else body.environment
    session = _get_site_session(request, body.site, env)
    _ensure_ready(session)

    pfi = PROJECT_TYPES[body.procurement_type]
    api = DesktopApiClient(session, site=body.site, environment=env, pfi=pfi, page_type="bidding")

    try:
        projects, user_id = api.purprjlistbyuser_with_user(purprj_code=code, pfi=pfi, page_type="bidding")
        exact = [r for r in projects if str(r.get("purprjCode", "")).strip() == code]
        if exact:
            projects = exact
        if not projects:
            raise ValueError(f"未找到项目编号 {code}（已结束或无权限的项目可能查不到）")
        project = projects[0]
        pro_id = project["purprjId"]
        api.setuserpurprj(pro_id, user_id, page_type="bidding")

        rv = api.selWinbidLetter(purprj_id=pro_id)
        all_rows = rv.get("rows", []) if isinstance(rv, dict) else []
        ready_rows = [
            r for r in all_rows if str(r.get("winbidNtfStatus", "")).strip() == str(STATUS_GENERATED)
        ]
        export_rows = all_rows if body.site == "ecp" else ready_rows

        wb = Workbook()
        ws = wb.active
        ws.title = "通知书附件上传"
        headers = [KEY_SUBBID, KEY_PKG, KEY_FILE, "当前状态（参考）", "已有附件（参考）", "中标单位（参考）"]
        fill = PatternFill("solid", fgColor="3A9B8F")
        bold_w = Font(bold=True, color="FFFFFF")
        for c, h in enumerate(headers, 1):
            cell = ws.cell(1, c, h)
            cell.fill, cell.font = fill, bold_w
            cell.alignment = Alignment(horizontal="center")
        for r_idx, d in enumerate(export_rows, 2):
            ws.cell(r_idx, 1, d.get("subbidName", ""))
            ws.cell(r_idx, 2, d.get("bidpkgName", ""))
            ws.cell(r_idx, 3, "")
            st = d.get("winbidNtfStatus")
            ws.cell(r_idx, 4, STATUS_NAMES.get(st, str(st) if st else ""))
            ws.cell(r_idx, 5, d.get("attachmentFileName", ""))
            ws.cell(r_idx, 6, d.get("orgName", ""))
        for i, w in enumerate([22, 12, 60, 14, 30, 28], 1):
            ws.column_dimensions[chr(64 + i)].width = w
        ws.freeze_panes = "A2"

        out_dir = request.app.state.container.settings.report_root / "notice_upload"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"通知书附件上传_{code}.xlsx"
        wb.save(out_path)
        wb.close()
    except HTTPException:
        raise
    except Exception as exc:
        msg = str(exc)
        code_err = "needs_login" if any(k in msg for k in ("登录", "token", "cookie", "加密")) else "query_failed"
        raise HTTPException(
            status_code=409 if code_err == "needs_login" else 400,
            detail={"code": code_err, "message": msg},
        ) from exc

    file_meta = _register_file(out_path, out_path.name)
    return {
        "project_name": str(project.get("purprjName") or code),
        "total_notices": len(all_rows),
        "ready_notices": len(ready_rows),
        "filtered_notices": len(all_rows) - len(export_rows),
        "template_file": file_meta,
        "preview": [
            {
                "subbid_name": str(d.get("subbidName") or ""),
                "pkg_name": str(d.get("bidpkgName") or ""),
                "status": STATUS_NAMES.get(d.get("winbidNtfStatus"), str(d.get("winbidNtfStatus") or "")),
                "attachment": str(d.get("attachmentFileName") or ""),
                "org_name": str(d.get("orgName") or ""),
            }
            for d in all_rows[:100]
        ],
    }


@router.post("/execute")
async def execute_upload(
    request: Request,
    site: Annotated[str, Form()] = "etp",
    environment: Annotated[str, Form()] = "external",
    procurement_type: Annotated[str, Form()] = "tender",
    project_code: Annotated[str, Form()] = ...,
    mapping_file: Annotated[UploadFile, File()] = ...,
) -> dict[str, Any]:
    if site not in {"etp", "ecp"}:
        raise HTTPException(status_code=400, detail="站点无效")
    env = "external" if site == "ecp" else environment
    code = project_code.strip()
    if not code:
        raise HTTPException(status_code=400, detail="请先填写项目编号")
    if not mapping_file.filename or not mapping_file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="映射表必须为 .xlsx 或 .xls 格式")

    session = _get_site_session(request, site, env)
    _ensure_ready(session)

    container = request.app.state.container
    up_dir = container.settings.upload_root / "notice_upload"
    up_dir.mkdir(parents=True, exist_ok=True)
    saved_map = up_dir / f"{uuid4().hex[:8]}_{os.path.basename(mapping_file.filename)}"
    saved_map.write_bytes(await mapping_file.read())

    pfi = PROJECT_TYPES.get(procurement_type, 1)
    api = DesktopApiClient(session, site=site, environment=env, pfi=pfi, page_type="bidding")

    job_id = f"ntf_{uuid4().hex[:10]}"
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "progress": 5,
        "logs": [],
        "error": "",
        "summary": {"ok": 0, "fail": 0, "skip": 0},
    }
    with _LOCK:
        _JOBS[job_id] = job_state

    def log(msg: str) -> None:
        with _LOCK:
            job_state["logs"].insert(0, {"at": _now_str(), "message": msg})
            job_state["logs"] = job_state["logs"][:200]

    def worker() -> None:
        try:
            log("启动中标通知书附件批量上传（上传并关联后将自动回查核实）！")
            projects, user_id = api.purprjlistbyuser_with_user(purprj_code=code, pfi=pfi, page_type="bidding")
            exact = [r for r in projects if str(r.get("purprjCode", "")).strip() == code]
            if exact:
                projects = exact
            if not projects:
                raise RuntimeError(f"未找到项目编号 {code}")
            pro_id = projects[0]["purprjId"]
            api.setuserpurprj(pro_id, user_id, page_type="bidding")
            log(f"项目已定位并激活：{projects[0].get('purprjName', code)}")

            headers, rows = read_simple_table(str(saved_map))
            for col in (KEY_SUBBID, KEY_PKG, KEY_FILE):
                if col not in headers:
                    raise RuntimeError(f"映射表缺少必要列「{col}」，请先使用「生成映射表」导出标准模板")

            rv = api.selWinbidLetter(purprj_id=pro_id)
            ntf_rows = rv.get("rows", []) if isinstance(rv, dict) else []
            log(f"查询到 {len(ntf_rows)} 条线上通知书记录。")
            ntf_index = {
                (str(r.get("subbidName", "")).strip(), str(r.get("bidpkgName", "")).strip()): r
                for r in ntf_rows
            }

            valid_rows = [
                (r.get(KEY_SUBBID, "").strip(), r.get(KEY_PKG, "").strip(), r.get(KEY_FILE, "").strip())
                for r in rows
                if r.get(KEY_SUBBID, "").strip() and r.get(KEY_PKG, "").strip() and r.get(KEY_FILE, "").strip()
            ]
            if not valid_rows:
                raise RuntimeError("映射表中没有有效行（分标名称、分包名称、附件文件路径均不能为空）")

            ok_cnt = fail_cnt = skip_cnt = 0
            total = len(valid_rows)
            for idx, (subbid, pkg, file_path) in enumerate(valid_rows, 1):
                ntf = ntf_index.get((subbid, pkg))
                if ntf is None:
                    log(f"[跳过] 找不到通知书记录：{subbid} / {pkg}")
                    skip_cnt += 1
                elif str(ntf.get("winbidNtfStatus", "")).strip() != str(STATUS_GENERATED):
                    sn = STATUS_NAMES.get(ntf.get("winbidNtfStatus"), str(ntf.get("winbidNtfStatus")))
                    log(f"[跳过] {subbid}_{pkg}：状态「{sn}」，仅「已生成」允许上传附件")
                    skip_cnt += 1
                elif not os.path.isfile(file_path):
                    log(f"[失败] {subbid}_{pkg}：本机找不到文件 → {file_path}")
                    fail_cnt += 1
                else:
                    fname = os.path.basename(file_path)
                    ntf_id = ntf.get("winbidNtfId")
                    try:
                        log(f"[上传] {subbid}_{pkg}：{fname}")
                        up_rv = api.upload_ntf_file(file_path)
                        server_path = up_rv.get("filepath")
                        if not server_path:
                            log(f"[失败] {subbid}_{pkg}：上传成功但未返回 filepath：{up_rv}")
                            fail_cnt += 1
                        else:
                            res = api.set_ntf_attachment([ntf_id], str(server_path), fname)
                            rv2 = res.get("resultValue") or {}
                            if site == "ecp":
                                linked = (
                                    res.get("successful") is True
                                    and isinstance(rv2, dict)
                                    and rv2.get("status") in (True, "true", "1")
                                )
                            else:
                                linked = res.get("successful") and (isinstance(rv2, dict) and rv2.get("status") or rv2)
                            if linked:
                                verify_rows = api.selWinbidLetter(purprj_id=pro_id).get("rows", [])
                                confirmed = next(
                                    (r.get("attachmentFileName", "") for r in verify_rows if r.get("winbidNtfId") == ntf_id),
                                    "",
                                )
                                if confirmed and (site != "ecp" or confirmed == fname):
                                    log(f"[回查通过] {subbid}_{pkg} → {confirmed}")
                                    ok_cnt += 1
                                else:
                                    log(f"[回查失败] {subbid}_{pkg}：预期附件 {fname}，读回 {confirmed or '空'}")
                                    fail_cnt += 1
                            else:
                                log(f"[失败] {subbid}_{pkg}：关联返回 hint={res.get('resultHint')} rv={rv2}")
                                fail_cnt += 1
                    except Exception as exc:
                        log(f"[异常] {subbid}_{pkg}：{exc}")
                        fail_cnt += 1

                with _LOCK:
                    job_state["summary"] = {"ok": ok_cnt, "fail": fail_cnt, "skip": skip_cnt}
                    job_state["progress"] = int(round(idx / total * 100))

            log(f"完成！成功 {ok_cnt} 条，失败 {fail_cnt} 条，跳过 {skip_cnt} 条。")
            with _LOCK:
                if site == "ecp" and fail_cnt:
                    job_state["status"] = "failed"
                    job_state["error"] = f"回查成功 {ok_cnt} 条，失败 {fail_cnt} 条，跳过 {skip_cnt} 条。请按行核对日志。"
                else:
                    job_state["status"] = "succeeded"
                job_state["progress"] = 100
        except Exception as exc:
            log(f"[失败] {exc}")
            with _LOCK:
                job_state["status"] = "failed"
                job_state["error"] = str(exc)

    threading.Thread(target=worker, name=f"ntf-{job_id}", daemon=True).start()
    return {"job_id": job_id, "status": "running"}


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with _LOCK:
        st = _JOBS.get(job_id)
        if not st:
            raise HTTPException(status_code=404, detail="通知书上传任务不存在")
        return dict(st)


@router.get("/files/{file_id}/download")
def download_file(file_id: str):
    with _LOCK:
        rec = _FILES.get(file_id)
    if not rec or not Path(rec["path"]).is_file():
        raise HTTPException(status_code=404, detail="模板文件不存在或已被清理")
    return FileResponse(
        path=rec["path"],
        filename=rec["filename"],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
