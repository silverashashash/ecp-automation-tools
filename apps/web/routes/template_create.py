from __future__ import annotations

import io
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from ecp_tools.tasks import OperationLevel, TaskStatus
from ecp_tools.template_create import (
    MATERIAL_CATEGORIES,
    TEMPLATE_TYPES,
    build_metadata,
)

from .agent_helpers import agent_target, etp_template_create_agents, target_agent_id
from .common import STATUS_LABELS, container, templates


router = APIRouter(prefix="/tools/template-create")
HOSTS = {
    "external": "ETP外网",
    "internal": "ETP内网",
}


def _selected_agent(app, agent_id: str):
    agent = next(
        (item for item in etp_template_create_agents(app) if item.agent_id == agent_id),
        None,
    )
    if agent is None:
        raise HTTPException(400, "请选择在线且支持 ETP 新建模板的执行设备")
    return agent


def _task(app, task_id: str):
    task = app.repository.get(task_id)
    if task is None or task.tool_code not in {"etp.template_create", "etp.template_convert"}:
        raise HTTPException(404, "任务不存在")
    return task


@router.get("")
def start_page(request: Request):
    app = container(request)
    return templates.TemplateResponse(
        request,
        "template_create/start.html",
        {
            "title": "ETP 新建详评模板",
            "active": "template_create",
            "hosts": HOSTS,
            "agents": etp_template_create_agents(app),
            "template_types": TEMPLATE_TYPES,
            "material_categories": MATERIAL_CATEGORIES,
        },
    )


async def _save_upload(app, task_id: str, upload: UploadFile, extensions: tuple[str, ...]):
    filename = upload.filename or ""
    if not filename.lower().endswith(extensions):
        raise HTTPException(400, f"文件格式无效，只接受：{', '.join(extensions)}")
    content = await upload.read(app.settings.max_upload_bytes + 1)
    if len(content) > app.settings.max_upload_bytes:
        raise HTTPException(400, "上传文件超过大小限制")
    return app.artifacts.save_upload(task_id, filename, io.BytesIO(content))


@router.post("/convert-word")
async def convert_word(request: Request, word_file: Annotated[UploadFile, File()]):
    app = container(request)
    task = app.repository.create_task(
        tool_code="etp.template_convert",
        site="etp",
        execution_node="mac-mini",
        operation_level=OperationLevel.READ,
        payload={"filename": word_file.filename or ""},
    )
    word_path = await _save_upload(app, task.task_id, word_file, (".docx",))
    app.runner.submit(task.task_id, lambda: app.template_create.convert_word(task.task_id, word_path))
    return RedirectResponse(f"/tools/template-create/{task.task_id}", 303)


@router.post("/prepare")
async def prepare_template(
    request: Request,
    environment: Annotated[str, Form()],
    agent_id: Annotated[str, Form()],
    template_name: Annotated[str, Form()],
    template_type: Annotated[str, Form()],
    material_category: Annotated[str, Form()],
    version: Annotated[str, Form()],
    lowest_score: Annotated[str, Form()],
    highest_score: Annotated[str, Form()],
    workbook_file: Annotated[UploadFile, File()],
):
    app = container(request)
    if environment not in HOSTS:
        raise HTTPException(400, "ETP 环境无效")
    _selected_agent(app, agent_id)
    try:
        metadata = build_metadata(
            name=template_name,
            template_type_label=template_type,
            material_category_label=material_category,
            version=version,
            lowest_score=lowest_score,
            highest_score=highest_score,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    task = app.repository.create_task(
        tool_code="etp.template_create",
        site="etp",
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.WRITE,
        payload={
            "environment": environment,
            "agent_id": agent_id,
            "filename": workbook_file.filename or "",
        },
    )
    workbook_path = await _save_upload(app, task.task_id, workbook_file, (".xlsx", ".xlsm"))
    app.runner.submit(
        task.task_id,
        lambda: app.template_create.prepare(task.task_id, metadata, workbook_path),
    )
    return RedirectResponse(f"/tools/template-create/{task.task_id}", 303)


@router.get("/{task_id}")
def task_page(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    creation_progress = task.result.get("creation_progress", {})
    if not isinstance(creation_progress, dict):
        creation_progress = {}
    progress_log = creation_progress.get("log", task.result.get("progress_log", []))
    if not isinstance(progress_log, list):
        progress_log = []
    context = {
        "title": "ETP 新建详评模板",
        "active": "template_create",
        "task": task,
        "status_label": STATUS_LABELS[task.status.value],
        "artifacts": app.repository.list_artifacts(task_id),
        "progress_message": str(
            creation_progress.get("message")
            or task.result.get("progress_message")
            or ""
        ),
        "progress_log": progress_log,
    }
    stage = str(task.result.get("stage", ""))
    if stage == "prepared" and task.status is TaskStatus.SUCCEEDED:
        return templates.TemplateResponse(request, "template_create/review.html", context)
    if stage in {"complete", "partial_failure"}:
        return templates.TemplateResponse(request, "template_create/result.html", context)
    return templates.TemplateResponse(request, "template_create/status.html", context)


@router.post("/{task_id}/confirm")
def confirm_template(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    if task.tool_code != "etp.template_create" or task.result.get("stage") != "prepared":
        raise HTTPException(409, "任务尚未完成预检或已经提交")
    if task.status not in {TaskStatus.SUCCEEDED, TaskStatus.NEEDS_LOGIN}:
        raise HTTPException(409, "任务正在执行或已经结束")
    _selected_agent(app, target_agent_id(task.execution_node))
    try:
        app.runner.submit(task_id, lambda: app.template_create.execute(task_id))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    return RedirectResponse(f"/tools/template-create/{task_id}", 303)


@router.post("/{task_id}/open-browser")
def open_login_browser(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    if task.tool_code != "etp.template_create":
        raise HTTPException(400, "该任务不需要 ETP 登录")
    agent_id = target_agent_id(task.execution_node)
    _selected_agent(app, agent_id)
    environment = str(task.payload.get("environment", ""))
    if environment not in HOSTS:
        raise HTTPException(400, "ETP 环境无效")
    app.repository.create_task(
        tool_code="agent.browser.open",
        site="etp",
        execution_node=task.execution_node,
        operation_level=OperationLevel.READ,
        payload={"site": "etp", "environment": environment},
    )
    return RedirectResponse(f"/tools/template-create/{task_id}", 303)
