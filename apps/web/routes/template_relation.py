from __future__ import annotations

import io
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from ecp_tools.tasks import OperationLevel, TaskStatus

from .agent_helpers import agent_target, etp_template_relation_agents, target_agent_id
from .common import STATUS_LABELS, container, templates


router = APIRouter(prefix="/tools/template-relation")
ENVIRONMENTS = {"external": "ETP 外网", "internal": "ETP 内网"}
PROCUREMENT_TYPES = {"tender": "招标采购", "non_tender": "非招标采购"}
PARENT_TOOLS = {
    "etp.template_relation",
    "etp.template_relation.generate_report",
    "etp.template_relation.verify_report",
}


def _selected_agent(app, agent_id: str):
    agent = next((item for item in etp_template_relation_agents(app) if item.agent_id == agent_id), None)
    if agent is None:
        raise HTTPException(400, "请选择在线且支持 ETP 模板关联的执行设备")
    return agent


def _validate_options(environment: str, procurement_type: str, project_code: str) -> str:
    if environment not in ENVIRONMENTS:
        raise HTTPException(400, "ETP 环境无效")
    if procurement_type not in PROCUREMENT_TYPES:
        raise HTTPException(400, "采购类型无效")
    normalized = project_code.strip()
    if not 1 <= len(normalized) <= 80 or not normalized.isprintable():
        raise HTTPException(400, "项目编号格式无效")
    return normalized


def _task(app, task_id: str):
    task = app.repository.get(task_id)
    if task is None or task.tool_code not in PARENT_TOOLS:
        raise HTTPException(404, "任务不存在")
    return task


def _new_task(app, tool_code: str, agent_id: str, environment: str, procurement_type: str, project_code: str, filename: str = ""):
    return app.repository.create_task(
        tool_code=tool_code,
        site="etp",
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.WRITE if tool_code == "etp.template_relation" else OperationLevel.READ,
        payload={
            "agent_id": agent_id,
            "environment": environment,
            "procurement_type": procurement_type,
            "project_code": project_code,
            "filename": filename,
        },
    )


@router.get("")
def start_page(request: Request):
    app = container(request)
    return templates.TemplateResponse(request, "template_relation/start.html", {
        "title": "ETP 模板关联", "active": "template_relation",
        "environments": ENVIRONMENTS, "procurement_types": PROCUREMENT_TYPES,
        "agents": etp_template_relation_agents(app),
    })


@router.post("/generate")
def generate(
    request: Request,
    environment: Annotated[str, Form()], procurement_type: Annotated[str, Form()],
    project_code: Annotated[str, Form()], agent_id: Annotated[str, Form()],
):
    app = container(request)
    _selected_agent(app, agent_id)
    project_code = _validate_options(environment, procurement_type, project_code)
    task = _new_task(app, "etp.template_relation.generate_report", agent_id, environment, procurement_type, project_code)
    app.runner.submit(task.task_id, lambda: app.template_relation.generate(task.task_id))
    return RedirectResponse(f"/tools/template-relation/{task.task_id}", 303)


@router.post("/prepare")
async def prepare(
    request: Request,
    environment: Annotated[str, Form()], procurement_type: Annotated[str, Form()],
    project_code: Annotated[str, Form()], agent_id: Annotated[str, Form()],
    workbook_file: Annotated[UploadFile, File()],
):
    app = container(request)
    _selected_agent(app, agent_id)
    project_code = _validate_options(environment, procurement_type, project_code)
    filename = workbook_file.filename or ""
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "只接受 .xlsx 或 .xlsm 文件")
    content = await workbook_file.read(app.settings.max_upload_bytes + 1)
    if len(content) > app.settings.max_upload_bytes:
        raise HTTPException(400, "上传文件超过大小限制")
    task = _new_task(app, "etp.template_relation", agent_id, environment, procurement_type, project_code, filename)
    workbook_path = app.artifacts.save_upload(task.task_id, filename, io.BytesIO(content))
    app.runner.submit(task.task_id, lambda: app.template_relation.prepare(task.task_id, workbook_path))
    return RedirectResponse(f"/tools/template-relation/{task.task_id}", 303)


@router.post("/verify")
def verify(
    request: Request,
    environment: Annotated[str, Form()], procurement_type: Annotated[str, Form()],
    project_code: Annotated[str, Form()], agent_id: Annotated[str, Form()],
):
    app = container(request)
    _selected_agent(app, agent_id)
    project_code = _validate_options(environment, procurement_type, project_code)
    task = _new_task(app, "etp.template_relation.verify_report", agent_id, environment, procurement_type, project_code)
    app.runner.submit(task.task_id, lambda: app.template_relation.verify(task.task_id))
    return RedirectResponse(f"/tools/template-relation/{task.task_id}", 303)


@router.get("/{task_id}")
def task_page(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    progress_log = task.result.get("progress_log", [])
    if not isinstance(progress_log, list):
        progress_log = []
    context = {
        "title": "ETP 模板关联", "active": "template_relation", "task": task,
        "status_label": STATUS_LABELS[task.status.value],
        "artifacts": app.repository.list_artifacts(task_id),
        "progress_message": str(task.result.get("progress_message", "")),
        "progress_log": progress_log,
    }
    stage = str(task.result.get("stage", ""))
    if stage in {"prepared", "invalid"} and task.status is TaskStatus.SUCCEEDED:
        return templates.TemplateResponse(request, "template_relation/review.html", context)
    if stage in {"generated", "verified", "complete", "partial_failure"}:
        return templates.TemplateResponse(request, "template_relation/result.html", context)
    return templates.TemplateResponse(request, "template_relation/status.html", context)


@router.post("/{task_id}/confirm")
def confirm(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    if task.tool_code != "etp.template_relation" or task.result.get("stage") != "prepared":
        raise HTTPException(409, "任务尚未通过预检或已经提交")
    if task.status not in {TaskStatus.SUCCEEDED, TaskStatus.NEEDS_LOGIN}:
        raise HTTPException(409, "任务正在执行或已经结束")
    _selected_agent(app, target_agent_id(task.execution_node))
    app.runner.submit(task_id, lambda: app.template_relation.execute(task_id))
    return RedirectResponse(f"/tools/template-relation/{task_id}", 303)


@router.post("/{task_id}/open-browser")
def open_browser(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    _selected_agent(app, target_agent_id(task.execution_node))
    app.repository.create_task(
        tool_code="agent.browser.open", site="etp", execution_node=task.execution_node,
        operation_level=OperationLevel.READ,
        payload={"site": "etp", "environment": str(task.payload.get("environment", "external"))},
    )
    return RedirectResponse(f"/tools/template-relation/{task_id}", 303)
