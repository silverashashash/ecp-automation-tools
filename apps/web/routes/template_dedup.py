from __future__ import annotations

import io
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from ecp_tools.agent import AgentPlatform
from ecp_tools.tasks import OperationLevel, TaskStatus

from .agent_helpers import (
    agent_target,
    etp_template_agents,
    target_agent_id,
)
from .common import STATUS_LABELS, container, templates


router = APIRouter(prefix="/tools/template-dedup")
HOSTS = {
    "external": ("ETP外网", "https://sgccetp.com.cn"),
    "internal": ("ETP内网", "https://etp.sgcc.com.cn"),
}


@router.get("")
def upload_page(request: Request):
    app = container(request)
    return templates.TemplateResponse(
        request,
        "template_dedup/upload.html",
        {
            "title": "ETP 模板查重",
            "active": "dedup",
            "hosts": HOSTS,
            "agents": etp_template_agents(app),
        },
    )


def _selected_agent(app, agent_id: str):
    agent = next(
        (item for item in etp_template_agents(app) if item.agent_id == agent_id),
        None,
    )
    if agent is None:
        raise HTTPException(400, "请选择在线且支持 ETP 模板读取的执行设备")
    return agent


def _task_agent(app, execution_node: str):
    agent_id = target_agent_id(execution_node)
    return next(
        (
            agent
            for agent in app.agent_repository.list_agents()
            if agent.agent_id == agent_id
        ),
        None,
    )


def _execution_label(agent, execution_node: str) -> str:
    if agent is None:
        return execution_node
    platform = "macOS" if agent.platform is AgentPlatform.MACOS else "Windows"
    return f"{agent.device_name} · {platform}"


@router.post("")
async def upload_templates(
    request: Request,
    environment: Annotated[str, Form()],
    agent_id: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()],
):
    app = container(request)
    if environment not in HOSTS:
        raise HTTPException(400, "ETP 环境无效")
    _selected_agent(app, agent_id)
    if not files or len(files) > app.settings.max_upload_files:
        raise HTTPException(400, f"一次最多上传 {app.settings.max_upload_files} 个文件")
    for upload in files:
        if not upload.filename or not upload.filename.lower().endswith(".docx"):
            raise HTTPException(400, "第一版只接受 .docx 文件")

    host = HOSTS[environment][1]
    task = app.repository.create_task(
        tool_code="etp.template_dedup",
        site="etp",
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.READ,
        payload={
            "host": host,
            "environment": environment,
            "agent_id": agent_id,
            "filenames": [upload.filename for upload in files],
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
            return RedirectResponse(f"/tools/template-dedup/{task.task_id}", 303)
        saved.append(
            app.artifacts.save_upload(task.task_id, upload.filename, io.BytesIO(content))
        )
    app.template_dedup.create_workspace(
        task.task_id,
        host=host,
        environment=environment,
        execution_node=agent_target(agent_id),
        upload_paths=saved,
    )
    app.runner.submit(task.task_id, lambda: app.template_dedup.parse_uploads(task.task_id))
    return RedirectResponse(f"/tools/template-dedup/{task.task_id}", 303)


@router.get("/{task_id}")
def task_page(request: Request, task_id: str):
    app = container(request)
    task = app.repository.get(task_id)
    if task is None or task.tool_code != "etp.template_dedup":
        raise HTTPException(404, "任务不存在")
    try:
        workspace = app.template_dedup.workspace(task_id)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    agent = _task_agent(app, task.execution_node)
    base = {
        "title": "ETP 模板查重",
        "active": "dedup",
        "task": task,
        "status_label": STATUS_LABELS[task.status.value],
        "execution_agent": agent,
        "execution_label": _execution_label(agent, task.execution_node),
        "activity": workspace.activity,
        "can_retry": bool(workspace.pending_action),
    }
    if task.status in {TaskStatus.QUEUED, TaskStatus.CLAIMED, TaskStatus.RUNNING}:
        return templates.TemplateResponse(request, "template_dedup/status.html", base)
    if task.status in {TaskStatus.FAILED, TaskStatus.NEEDS_LOGIN}:
        return templates.TemplateResponse(request, "template_dedup/status.html", base)
    stage = task.result.get("stage")
    if stage == "parsed":
        return templates.TemplateResponse(
            request, "template_dedup/search.html", {**base, "result": task.result}
        )
    if stage == "candidates":
        return templates.TemplateResponse(
            request, "template_dedup/candidates.html", {**base, "result": task.result}
        )
    if stage == "complete":
        return templates.TemplateResponse(
            request,
            "template_dedup/result.html",
            {**base, "result": task.result, "artifacts": app.repository.list_artifacts(task_id)},
        )
    return templates.TemplateResponse(request, "template_dedup/status.html", base)


@router.post("/{task_id}/open-browser")
def open_login_browser(request: Request, task_id: str):
    app = container(request)
    task = app.repository.get(task_id)
    if task is None or task.tool_code != "etp.template_dedup":
        raise HTTPException(404, "任务不存在")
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
    return RedirectResponse(f"/tools/template-dedup/{task_id}", 303)


@router.post("/{task_id}/search")
def search_candidates(
    request: Request,
    task_id: str,
    search_mode: Annotated[str, Form()],
    query: Annotated[str, Form()] = "",
    force_refresh: Annotated[bool, Form()] = False,
):
    app = container(request)
    workspace = app.template_dedup.workspace(task_id)
    workspace.pending_action = "search"
    workspace.pending_params = {
        "mode": search_mode,
        "query": query,
        "force_refresh": force_refresh,
    }
    app.runner.submit(
        task_id,
        lambda: app.template_dedup.search(
            task_id, mode=search_mode, query=query, force_refresh=force_refresh
        ),
    )
    return RedirectResponse(f"/tools/template-dedup/{task_id}", 303)


@router.post("/{task_id}/compare")
def compare_candidates(
    request: Request,
    task_id: str,
    selections: Annotated[list[str], Form()],
):
    app = container(request)
    workspace = app.template_dedup.workspace(task_id)
    workspace.pending_action = "compare"
    workspace.pending_params = {"selection_keys": list(selections)}
    app.runner.submit(
        task_id, lambda: app.template_dedup.compare(task_id, selections)
    )
    return RedirectResponse(f"/tools/template-dedup/{task_id}", 303)


@router.post("/{task_id}/export-elements")
def export_elements(
    request: Request,
    task_id: str,
    selections: Annotated[list[str], Form()],
):
    app = container(request)
    workspace = app.template_dedup.workspace(task_id)
    workspace.pending_action = "export"
    workspace.pending_params = {"selection_keys": list(selections)}
    app.runner.submit(
        task_id, lambda: app.template_dedup.export_elements(task_id, selections)
    )
    return RedirectResponse(f"/tools/template-dedup/{task_id}", 303)


@router.post("/{task_id}/resume")
def resume_task(request: Request, task_id: str):
    app = container(request)
    workspace = app.template_dedup.workspace(task_id)
    action = workspace.pending_action
    params = workspace.pending_params
    if action == "search":
        operation = lambda: app.template_dedup.search(task_id, **params)
    elif action == "compare":
        operation = lambda: app.template_dedup.compare(task_id, params["selection_keys"])
    elif action == "export":
        operation = lambda: app.template_dedup.export_elements(
            task_id, params["selection_keys"]
        )
    else:
        raise HTTPException(400, "没有可继续的操作")
    app.runner.submit(task_id, operation)
    return RedirectResponse(f"/tools/template-dedup/{task_id}", 303)
