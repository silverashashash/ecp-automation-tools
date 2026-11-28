from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from ecp_tools.agent import AgentPlatform
from ecp_tools.tasks import OperationLevel, TaskStatus

from .agent_helpers import (
    agent_is_online,
    agent_project_sites,
    agent_supports,
    agent_target,
    site_project_capability,
    target_agent_id,
)
from .common import STATUS_LABELS, container, templates


router = APIRouter(prefix="/tools/ecp-projects")
TASK_CODES = {"project.lookup", "ecp.project.lookup"}


def _available_agents(app):
    return tuple(
        agent
        for agent in app.agent_repository.list_agents()
        if not agent.revoked_at and agent_is_online(agent) and agent_project_sites(agent)
    )


def _agent_choices(app):
    return tuple(
        {"record": agent, "sites": agent_project_sites(agent)}
        for agent in _available_agents(app)
    )


def _selected_agent(app, agent_id: str, site: str):
    agent = next(
        (item for item in _available_agents(app) if item.agent_id == agent_id),
        None,
    )
    if agent is None:
        raise HTTPException(400, "请选择在线的执行设备")
    if not agent_supports(agent, site_project_capability(site)):
        raise HTTPException(400, "执行设备不支持所选网站查询")
    if site == "ecp" and agent.platform is not AgentPlatform.WINDOWS:
        raise HTTPException(400, "ECP 查询只能由 Windows Agent 执行")
    return agent


def _task_agent(app, execution_node: str):
    agent_id = target_agent_id(execution_node)
    return next(
        (agent for agent in app.agent_repository.list_agents() if agent.agent_id == agent_id),
        None,
    )


@router.get("")
def project_lookup_page(request: Request):
    app = container(request)
    return templates.TemplateResponse(
        request,
        "ecp_projects/index.html",
        {
            "title": "项目查询",
            "active": "projects",
            "agents": _agent_choices(app),
        },
    )


@router.post("")
def create_project_lookup(
    request: Request,
    project_code: str = Form(...),
    agent_id: str = Form(...),
    site: str = Form(...),
    environment: str = Form("external"),
):
    app = container(request)
    project_code = project_code.strip()
    if not 1 <= len(project_code) <= 80 or not project_code.isprintable():
        raise HTTPException(400, "项目编号格式无效")
    if site not in {"ecp", "etp"}:
        raise HTTPException(400, "网站无效")
    if environment not in {"external", "internal"}:
        raise HTTPException(400, "环境无效")
    if site == "ecp" and environment != "external":
        raise HTTPException(400, "ECP 仅支持外网查询")
    _selected_agent(app, agent_id, site)
    task = app.repository.create_task(
        tool_code="project.lookup",
        site=site,
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.READ,
        payload={"site": site, "project_code": project_code, "environment": environment},
    )
    return RedirectResponse(f"/tools/ecp-projects/{task.task_id}", 303)


@router.get("/{task_id}")
def project_lookup_status(request: Request, task_id: str):
    app = container(request)
    task = app.repository.get(task_id)
    if task is None or task.tool_code not in TASK_CODES:
        raise HTTPException(404, "任务不存在")
    agent = _task_agent(app, task.execution_node)
    return templates.TemplateResponse(
        request,
        "ecp_projects/status.html",
        {
            "title": "项目查询",
            "active": "projects",
            "task": task,
            "status_label": STATUS_LABELS[task.status.value],
            "waiting": task.status in {
                TaskStatus.QUEUED,
                TaskStatus.CLAIMED,
                TaskStatus.RUNNING,
            },
            "execution_label": (
                f"{agent.device_name} · {'macOS' if agent.platform is AgentPlatform.MACOS else 'Windows'}"
                if agent
                else task.execution_node
            ),
        },
    )


@router.post("/{task_id}/retry")
def retry_project_lookup(request: Request, task_id: str):
    app = container(request)
    old = app.repository.get(task_id)
    if old is None or old.tool_code not in TASK_CODES:
        raise HTTPException(404, "任务不存在")
    agent_id = target_agent_id(old.execution_node)
    site = str(old.payload.get("site", old.site or "ecp"))
    _selected_agent(app, agent_id, site)
    task = app.repository.create_task(
        tool_code="project.lookup",
        site=site,
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.READ,
        payload={
            "site": site,
            "project_code": str(old.payload.get("project_code", "")),
            "environment": str(old.payload.get("environment", "external")),
        },
    )
    return RedirectResponse(f"/tools/ecp-projects/{task.task_id}", 303)
