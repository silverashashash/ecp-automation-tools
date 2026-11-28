from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ecp_tools.tasks import OperationLevel, TaskStatus

MODULE_META = {
    "name": "template_dedup_api",
    "description": "13 ETP 模板查重原生本机直连 API（Word 上传、线上模板检索、差异对比报告与要素导出）",
}

router = APIRouter(prefix="/api/v1/template-dedup", tags=["template_dedup"])

HOSTS = {
    "external": ("ETP 外网", "https://sgccetp.com.cn"),
    "internal": ("ETP 内网", "https://etp.sgcc.com.cn"),
}


class SearchRequest(BaseModel):
    search_mode: str = "keyword"
    query: str = ""
    force_refresh: bool = False


class SelectionsRequest(BaseModel):
    selections: list[str]


def _serialize_task(app, task_id: str) -> dict[str, Any]:
    task = app.repository.get(task_id)
    if task is None or task.tool_code != "etp.template_dedup":
        raise HTTPException(status_code=404, detail="模板查重任务不存在")
    activity = ""
    can_retry = False
    try:
        ws = app.template_dedup.workspace(task_id)
        activity = str(ws.activity or "")
        can_retry = bool(ws.pending_action)
    except Exception:
        pass
    artifacts = app.repository.list_artifacts(task_id)
    return {
        "task_id": task.task_id,
        "status": task.status.value,
        "progress": task.progress,
        "error_code": task.error_code,
        "error_message": task.error_message,
        "stage": str(task.result.get("stage", "")),
        "activity": activity,
        "can_retry": can_retry,
        "payload": dict(task.payload),
        "result": dict(task.result),
        "artifacts": [
            {
                "artifact_id": a["artifact_id"],
                "filename": a["filename"],
                "download_url": f"/api/v1/template-dedup/artifacts/{a['artifact_id']}/download",
            }
            for a in artifacts
        ],
        "updated_at": task.updated_at,
    }


@router.post("/upload")
async def upload_templates(
    request: Request,
    environment: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()],
) -> dict[str, Any]:
    app = request.app.state.container
    if environment not in HOSTS:
        raise HTTPException(status_code=400, detail="ETP 环境无效")
    if not files or len(files) > app.settings.max_upload_files:
        raise HTTPException(status_code=400, detail=f"一次最多上传 {app.settings.max_upload_files} 个 Word 文件")
    for upload in files:
        if not upload.filename or not upload.filename.lower().endswith(".docx"):
            raise HTTPException(status_code=400, detail="仅支持 .docx 格式的 Word 文件")

    host = HOSTS[environment][1]
    task = app.repository.create_task(
        tool_code="etp.template_dedup",
        site="etp",
        execution_node="agent:local-hub",
        operation_level=OperationLevel.READ,
        payload={
            "host": host,
            "environment": environment,
            "agent_id": "local-hub",
            "filenames": [u.filename for u in files],
        },
    )
    saved = []
    for upload in files:
        content = await upload.read(app.settings.max_upload_bytes + 1)
        if len(content) > app.settings.max_upload_bytes:
            app.repository.update_status(
                task.task_id,
                TaskStatus.FAILED,
                error_code="upload_too_large",
                error_message=f"{upload.filename} 超过大小限制",
            )
            return {"task_id": task.task_id, "status": "failed"}
        saved.append(app.artifacts.save_upload(task.task_id, upload.filename, io.BytesIO(content)))

    app.template_dedup.create_workspace(
        task.task_id,
        host=host,
        environment=environment,
        execution_node="agent:local-hub",
        upload_paths=saved,
    )
    app.runner.submit(task.task_id, lambda: app.template_dedup.parse_uploads(task.task_id))
    return {"task_id": task.task_id, "status": "running"}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    return _serialize_task(app, task_id)


@router.post("/tasks/{task_id}/search")
def search_candidates(task_id: str, body: SearchRequest, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    try:
        ws = app.template_dedup.workspace(task_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    ws.pending_action = "search"
    ws.pending_params = {
        "mode": body.search_mode,
        "query": body.query.strip(),
        "force_refresh": body.force_refresh,
    }
    app.runner.submit(
        task_id,
        lambda: app.template_dedup.search(
            task_id,
            mode=body.search_mode,
            query=body.query.strip(),
            force_refresh=body.force_refresh,
        ),
    )
    return {"task_id": task_id, "status": "running"}


@router.post("/tasks/{task_id}/compare")
def compare_candidates(task_id: str, body: SelectionsRequest, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    if not body.selections:
        raise HTTPException(status_code=400, detail="请至少勾选一个要对比的候选模板")
    try:
        ws = app.template_dedup.workspace(task_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    ws.pending_action = "compare"
    ws.pending_params = {"selection_keys": list(body.selections)}
    app.runner.submit(task_id, lambda: app.template_dedup.compare(task_id, body.selections))
    return {"task_id": task_id, "status": "running"}


@router.post("/tasks/{task_id}/export-elements")
def export_elements(task_id: str, body: SelectionsRequest, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    if not body.selections:
        raise HTTPException(status_code=400, detail="请至少勾选一个要导出要素的模板")
    try:
        ws = app.template_dedup.workspace(task_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    ws.pending_action = "export"
    ws.pending_params = {"selection_keys": list(body.selections)}
    app.runner.submit(task_id, lambda: app.template_dedup.export_elements(task_id, body.selections))
    return {"task_id": task_id, "status": "running"}


@router.post("/tasks/{task_id}/resume")
def resume_task(task_id: str, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    try:
        ws = app.template_dedup.workspace(task_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    action = ws.pending_action
    params = ws.pending_params
    if action == "search":
        op = lambda: app.template_dedup.search(task_id, **params)
    elif action == "compare":
        op = lambda: app.template_dedup.compare(task_id, params["selection_keys"])
    elif action == "export":
        op = lambda: app.template_dedup.export_elements(task_id, params["selection_keys"])
    else:
        raise HTTPException(status_code=400, detail="没有可继续执行的操作")
    app.runner.submit(task_id, op)
    return {"task_id": task_id, "status": "running"}


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, request: Request):
    app = request.app.state.container
    artifact = app.repository.get_artifact(artifact_id)
    if artifact is None or not Path(artifact["path"]).is_file():
        raise HTTPException(status_code=404, detail="报告或附件不存在")
    return FileResponse(
        path=Path(artifact["path"]),
        filename=artifact["filename"],
        media_type=artifact["media_type"],
    )
