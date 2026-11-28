from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from ecp_tools.tasks import OperationLevel, TaskStatus

from .agent_helpers import agent_target, etp_subbid_agents, target_agent_id
from .common import STATUS_LABELS, container, templates


router = APIRouter(prefix="/tools/subbid")
ENVIRONMENTS = {"external": "ETP 外网", "internal": "ETP 内网"}
PROCUREMENT_TYPES = {"tender": "招标采购", "non_tender": "非招标采购"}
TOOL_CODE = "etp.subbid.generate_report"


def _selected_agent(app, agent_id: str):
    agent = next((item for item in etp_subbid_agents(app) if item.agent_id == agent_id), None)
    if agent is None:
        raise HTTPException(400, "请选择在线且支持 ETP 分标读取的执行设备")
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
    if task is None or task.tool_code != TOOL_CODE:
        raise HTTPException(404, "任务不存在")
    return task


@router.get("")
def start_page(request: Request):
    app = container(request)
    return templates.TemplateResponse(
        request,
        "subbid/start.html",
        {
            "title": "ETP 分标分包",
            "active": "subbid",
            "environments": ENVIRONMENTS,
            "procurement_types": PROCUREMENT_TYPES,
            "agents": etp_subbid_agents(app),
        },
    )


@router.post("/generate")
def generate(
    request: Request,
    environment: Annotated[str, Form()],
    procurement_type: Annotated[str, Form()],
    project_code: Annotated[str, Form()],
    agent_id: Annotated[str, Form()],
):
    app = container(request)
    _selected_agent(app, agent_id)
    normalized_code = _validate_options(environment, procurement_type, project_code)
    task = app.repository.create_task(
        tool_code=TOOL_CODE,
        site="etp",
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.READ,
        payload={
            "agent_id": agent_id,
            "environment": environment,
            "procurement_type": procurement_type,
            "project_code": normalized_code,
        },
    )
    app.runner.submit(task.task_id, lambda: app.subbid.generate(task.task_id))
    return RedirectResponse(f"/tools/subbid/{task.task_id}", 303)


@router.get("/{task_id}")
def task_page(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    progress_log = task.result.get("progress_log", [])
    if not isinstance(progress_log, list):
        progress_log = []
    context = {
        "title": "ETP 分标分包",
        "active": "subbid",
        "task": task,
        "status_label": STATUS_LABELS[task.status.value],
        "artifacts": app.repository.list_artifacts(task_id),
        "progress_message": str(task.result.get("progress_message", "")),
        "progress_log": progress_log,
    }
    if task.status is TaskStatus.SUCCEEDED and task.result.get("stage") == "generated":
        return templates.TemplateResponse(request, "subbid/result.html", context)
    return templates.TemplateResponse(request, "subbid/status.html", context)


@router.post("/{task_id}/open-browser")
def open_browser(request: Request, task_id: str):
    app = container(request)
    task = _task(app, task_id)
    _selected_agent(app, target_agent_id(task.execution_node))
    environment = str(task.payload.get("environment", ""))
    if environment not in ENVIRONMENTS:
        raise HTTPException(400, "ETP 环境无效")
    app.repository.create_task(
        tool_code="agent.browser.open",
        site="etp",
        execution_node=task.execution_node,
        operation_level=OperationLevel.READ,
        payload={"site": "etp", "environment": environment},
    )
    return RedirectResponse(f"/tools/subbid/{task_id}", 303)
