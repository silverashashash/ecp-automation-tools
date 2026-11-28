from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ecp_tools.tasks import OperationLevel, TaskStatus

MODULE_META = {
    "name": "template_relation_api",
    "description": "09 ECP / 08 ETP 模板关联（生成导入表、预检、确认关联与核对当前关联）",
}

router = APIRouter(prefix="/api/v1/template-relation", tags=["template_relation"])

PARENT_TOOLS = {
    "etp.template_relation",
    "etp.template_relation.generate_report",
    "etp.template_relation.verify_report",
}


class RelationProjectRequest(BaseModel):
    site: str = Field("etp", pattern="^(etp|ecp)$")
    environment: str = Field("external", pattern="^(external|internal)$")
    procurement_type: str = Field("tender", pattern="^(tender|non_tender)$")
    project_code: str = Field(..., min_length=1, max_length=80)


def _new_task(
    app,
    tool_code: str,
    site: str,
    environment: str,
    procurement_type: str,
    project_code: str,
    filename: str = "",
):
    resolved_env = "external" if site == "ecp" else environment
    return app.repository.create_task(
        tool_code=tool_code,
        site=site,
        execution_node="agent:local-hub",
        operation_level=OperationLevel.WRITE if tool_code == "etp.template_relation" else OperationLevel.READ,
        payload={
            "agent_id": "local-hub",
            "site": site,
            "environment": resolved_env,
            "procurement_type": procurement_type,
            "project_code": project_code.strip(),
            "filename": filename,
        },
    )


def _serialize_task(app, task_id: str) -> dict[str, Any]:
    task = app.repository.get(task_id)
    if task is None or task.tool_code not in PARENT_TOOLS:
        raise HTTPException(status_code=404, detail="模板关联任务不存在")
    progress_log = task.result.get("progress_log", [])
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
        "progress_message": str(task.result.get("progress_message", "")),
        "progress_log": progress_log,
        "result": dict(task.result),
        "payload": dict(task.payload),
        "artifacts": [
            {
                "artifact_id": a["artifact_id"],
                "filename": a["filename"],
                "download_url": f"/api/v1/template-relation/artifacts/{a['artifact_id']}/download",
            }
            for a in artifacts
        ],
        "updated_at": task.updated_at,
    }


@router.post("/generate")
def generate_report(body: RelationProjectRequest, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    code = body.project_code.strip()
    if not code or not code.isprintable():
        raise HTTPException(status_code=400, detail="项目编号格式无效")
    task = _new_task(
        app,
        "etp.template_relation.generate_report",
        body.site,
        body.environment,
        body.procurement_type,
        code,
    )
    app.runner.submit(task.task_id, lambda: app.template_relation.generate(task.task_id))
    return {"task_id": task.task_id, "status": task.status.value}


@router.post("/verify")
def verify_report(body: RelationProjectRequest, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    code = body.project_code.strip()
    if not code or not code.isprintable():
        raise HTTPException(status_code=400, detail="项目编号格式无效")
    task = _new_task(
        app,
        "etp.template_relation.verify_report",
        body.site,
        body.environment,
        body.procurement_type,
        code,
    )
    app.runner.submit(task.task_id, lambda: app.template_relation.verify(task.task_id))
    return {"task_id": task.task_id, "status": task.status.value}


@router.post("/prepare")
async def prepare_relation(
    request: Request,
    environment: Annotated[str, Form()],
    procurement_type: Annotated[str, Form()],
    project_code: Annotated[str, Form()],
    workbook_file: Annotated[UploadFile, File()],
    site: Annotated[str, Form()] = "etp",
) -> dict[str, Any]:
    app = request.app.state.container
    if site not in {"etp", "ecp"}:
        raise HTTPException(status_code=400, detail="站点无效")
    resolved_env = "external" if site == "ecp" else environment
    if resolved_env not in {"external", "internal"}:
        raise HTTPException(status_code=400, detail="环境无效")
    if procurement_type not in {"tender", "non_tender"}:
        raise HTTPException(status_code=400, detail="采购类型无效")
    code = project_code.strip()
    if not code or not code.isprintable():
        raise HTTPException(status_code=400, detail="项目编号格式无效")
    filename = workbook_file.filename or ""
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=400, detail="只接受 .xlsx 或 .xlsm 导入表")

    content = await workbook_file.read(app.settings.max_upload_bytes + 1)
    if len(content) > app.settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="上传文件超过大小限制")

    task = _new_task(app, "etp.template_relation", site, resolved_env, procurement_type, code, filename)
    workbook_path = app.artifacts.save_upload(task.task_id, filename, io.BytesIO(content))
    app.runner.submit(task.task_id, lambda: app.template_relation.prepare(task.task_id, workbook_path))
    return {"task_id": task.task_id, "status": task.status.value}


@router.post("/tasks/{task_id}/confirm")
def confirm_relation(task_id: str, request: Request) -> dict[str, Any]:
    app = request.app.state.container
    task = app.repository.get(task_id)
    if task is None or task.tool_code != "etp.template_relation":
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.result.get("stage") != "prepared":
        raise HTTPException(status_code=409, detail="任务尚未通过预检或已经提交")
    if task.status not in {TaskStatus.SUCCEEDED, TaskStatus.NEEDS_LOGIN}:
        raise HTTPException(status_code=409, detail="任务正在执行或已经结束")
    app.runner.submit(task_id, lambda: app.template_relation.execute(task_id))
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
        raise HTTPException(status_code=404, detail="导出文件不存在或已被清理")
    return FileResponse(
        path=Path(artifact["path"]),
        filename=artifact["filename"],
        media_type=artifact["media_type"],
    )
