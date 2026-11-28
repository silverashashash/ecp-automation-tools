from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ecp_tools.tasks import OperationLevel, TaskStatus
from ecp_tools.template_create import (
    MATERIAL_CATEGORIES,
    TEMPLATE_TYPES,
    build_metadata,
)
from ecp_tools.template_create.core import ECP_ORGANIZATION_IDS, ORGANIZATION_IDS

MODULE_META = {
    "name": "template_create_api",
    "description": "10 ECP / ETP 新建详评模板（Word 转要素表、预检与确认写入）",
}

router = APIRouter(prefix="/api/v1/template-create", tags=["template_create"])


class ConvertFromRelayRequest(BaseModel):
    source_task_id: str
    filename: str = ""
    site: Literal["ecp", "etp"] = "etp"


def _serialize_task(app, task_id: str) -> dict[str, Any]:
    task = app.repository.get(task_id)
    if task is None or task.tool_code not in {"etp.template_create", "etp.template_convert"}:
        raise HTTPException(status_code=404, detail="新建详评模板任务不存在")
    creation_progress = task.result.get("creation_progress", {})
    if not isinstance(creation_progress, dict):
        creation_progress = {}
    progress_log = creation_progress.get("log", task.result.get("progress_log", []))
    if not isinstance(progress_log, list):
        progress_log = []
    artifacts = app.repository.list_artifacts(task_id)
    return {
        "task_id": task.task_id,
        "tool_code": task.tool_code,
        "status": task.status.value,
        "progress": task.progress,
        "error_code": task.error_code,
        "error_message": task.error_message,
        "stage": str(task.result.get("stage", "")),
        "progress_message": str(
            creation_progress.get("message")
            or task.result.get("progress_message")
            or ""
        ),
        "progress_log": progress_log,
        "result": dict(task.result),
        "payload": dict(task.payload),
        "artifacts": [
            {
                "artifact_id": a["artifact_id"],
                "filename": a["filename"],
                "download_url": f"/api/v1/template-create/artifacts/{a['artifact_id']}/download",
            }
            for a in artifacts
        ],
        "updated_at": task.updated_at,
    }


@router.get("/options")
def get_options() -> dict[str, Any]:
    return {
        "ecp_default_org_ids": [str(value) for value in ECP_ORGANIZATION_IDS],
        "template_types": list(TEMPLATE_TYPES.keys()) if isinstance(TEMPLATE_TYPES, dict) else list(TEMPLATE_TYPES),
        "material_categories": list(MATERIAL_CATEGORIES.keys()) if isinstance(MATERIAL_CATEGORIES, dict) else list(MATERIAL_CATEGORIES),
    }


@router.post("/convert-word")
async def convert_word(
    request: Request,
    word_file: Annotated[UploadFile, File()],
    site: Annotated[Literal["ecp", "etp"], Form()] = "etp",
) -> dict[str, Any]:
    app = request.app.state.container
    filename = word_file.filename or ""
    if not filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="请上传 .docx 格式的 Word 文件")
    content = await word_file.read(app.settings.max_upload_bytes + 1)
    if len(content) > app.settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="上传文件超过大小限制")

    task = app.repository.create_task(
        tool_code="etp.template_convert",
        site=site,
        execution_node="agent:local-hub",
        operation_level=OperationLevel.READ,
        payload={"filename": filename},
    )
    word_path = app.artifacts.save_upload(task.task_id, filename, io.BytesIO(content))
    app.runner.submit(task.task_id, lambda: app.template_create.convert_word(task.task_id, word_path))
    return {"task_id": task.task_id, "status": task.status.value}


@router.post("/convert-from-dedup")
def convert_from_dedup(body: ConvertFromRelayRequest, request: Request) -> dict[str, Any]:
    """Word 文件接力：直接复用 13 模板查重任务中已上传的 .docx 转换为要素 Excel，无需重复上传。"""
    app = request.app.state.container
    src_task = app.repository.get(body.source_task_id)
    if src_task is None or src_task.tool_code != "etp.template_dedup":
        raise HTTPException(status_code=404, detail="源查重任务不存在")
    upload_dir = app.artifacts.create_task_directory(body.source_task_id) / "uploads"
    candidates = sorted(upload_dir.glob("*.docx")) if upload_dir.is_dir() else []
    chosen: Path | None = None
    if body.filename:
        for p in candidates:
            if p.name == body.filename or p.name.endswith(body.filename):
                chosen = p
                break
    if chosen is None and candidates:
        chosen = candidates[0]
    if chosen is None or not chosen.is_file():
        raise HTTPException(status_code=404, detail="未在查重任务中找到可接力的 Word 文件")

    task = app.repository.create_task(
        tool_code="etp.template_convert",
        site=body.site,
        execution_node="agent:local-hub",
        operation_level=OperationLevel.READ,
        payload={"filename": chosen.name, "relayed_from": body.source_task_id},
    )
    word_path = app.artifacts.save_upload(task.task_id, chosen.name, io.BytesIO(chosen.read_bytes()))
    app.runner.submit(task.task_id, lambda: app.template_create.convert_word(task.task_id, word_path))
    return {"task_id": task.task_id, "filename": chosen.name, "status": task.status.value}


@router.post("/prepare")
async def prepare_template(
    request: Request,
    environment: Annotated[str, Form()],
    template_name: Annotated[str, Form()],
    template_type: Annotated[str, Form()],
    material_category: Annotated[str, Form()],
    version: Annotated[str, Form()],
    lowest_score: Annotated[str, Form()],
    highest_score: Annotated[str, Form()],
    workbook_file: Annotated[UploadFile, File()],
    site: Annotated[str, Form()] = "etp",
    organization_id: Annotated[str, Form()] = "",
) -> dict[str, Any]:
    app = request.app.state.container
    if site not in {"etp", "ecp"}:
        raise HTTPException(status_code=400, detail="站点无效")
    resolved_env = "external" if site == "ecp" else environment
    if resolved_env not in {"external", "internal"}:
        raise HTTPException(status_code=400, detail="环境无效")
    filename = workbook_file.filename or ""
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 或 .xlsm 格式的要素表")
    try:
        org_values = tuple(
            int(value.strip())
            for value in organization_id.replace("，", ",").split(",")
            if value.strip()
        )
        if any(value <= 0 for value in org_values):
            raise ValueError("适用单位 orgId 必须是正整数")
        metadata = build_metadata(
            name=template_name,
            template_type_label=template_type,
            material_category_label=material_category,
            version=version,
            lowest_score=lowest_score,
            highest_score=highest_score,
            organization_ids=org_values or (ECP_ORGANIZATION_IDS if site == "ecp" else ORGANIZATION_IDS),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    content = await workbook_file.read(app.settings.max_upload_bytes + 1)
    if len(content) > app.settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="上传文件超过大小限制")

    task = app.repository.create_task(
        tool_code="etp.template_create",
        site=site,
        execution_node="agent:local-hub",
        operation_level=OperationLevel.WRITE,
        payload={
            "site": site,
            "environment": resolved_env,
            "agent_id": "local-hub",
            "filename": filename,
        },
    )
    workbook_path = app.artifacts.save_upload(task.task_id, filename, io.BytesIO(content))
    app.runner.submit(
        task.task_id,
        lambda: app.template_create.prepare(task.task_id, metadata, workbook_path),
    )
    return {"task_id": task.task_id, "status": task.status.value}


@router.post("/tasks/{task_id}/confirm")
def confirm_template(task_id: str, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    task = app.repository.get(task_id)
    if task is None or task.tool_code != "etp.template_create":
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.result.get("stage") != "prepared":
        raise HTTPException(status_code=409, detail="任务尚未完成预检或已经提交")
    if task.status not in {TaskStatus.SUCCEEDED, TaskStatus.NEEDS_LOGIN}:
        raise HTTPException(status_code=409, detail="任务正在执行或已经结束")
    try:
        app.runner.submit(task_id, lambda: app.template_create.execute(task_id))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"task_id": task_id, "status": "running"}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    return _serialize_task(app, task_id)


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, request: Request):
    app = request.app.state.container
    artifact = app.repository.get_artifact(artifact_id)
    if artifact is None or not Path(artifact["path"]).is_file():
        raise HTTPException(status_code=404, detail="文件不存在或已被清理")
    return FileResponse(
        path=Path(artifact["path"]),
        filename=artifact["filename"],
        media_type=artifact["media_type"],
    )
