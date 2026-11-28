from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from ecp_tools.tasks import OperationLevel

from .agent_helpers import agent_is_online, agent_supports, agent_target
from .common import STATUS_LABELS, container, templates


router = APIRouter()


def _agent_rows(app):
    rows = []
    for agent in app.agent_repository.list_agents():
        rows.append(
            {
                "record": agent,
                "online": agent_is_online(agent),
                "task": app.agent_repository.active_task(agent.agent_id),
                "ecp_browser": agent_supports(agent, "ecp.browser.open"),
                "ecp_status": agent_supports(agent, "ecp.session.status"),
                "etp_browser": agent_supports(agent, "etp.browser.open"),
                "etp_status": agent_supports(agent, "etp.session.status"),
            }
        )
    return rows


def _page(request: Request, pairing_code: str = ""):
    app = container(request)
    return templates.TemplateResponse(
        request,
        "nodes/index.html",
        {
            "title": "执行节点",
            "active": "nodes",
            "agents": _agent_rows(app),
            "pairing_code": pairing_code,
            "status_labels": STATUS_LABELS,
        },
    )


def _active_agent(app, agent_id: str, capability: str):
    agent = next(
        (item for item in app.agent_repository.list_agents() if item.agent_id == agent_id),
        None,
    )
    if agent is None or agent.revoked_at:
        raise HTTPException(404, "执行设备不存在或已撤销")
    if not agent_is_online(agent):
        raise HTTPException(409, "执行设备当前离线")
    if not agent_supports(agent, capability):
        raise HTTPException(400, "执行设备不支持该操作")
    return agent


@router.get("/nodes")
def nodes_page(request: Request):
    return _page(request)


@router.post("/nodes/agents/pairing-code")
def create_pairing_code(request: Request):
    code = container(request).agent_repository.create_pairing_code()
    return _page(request, pairing_code=code)


@router.post("/nodes/agents/{agent_id}/open-browser")
def queue_browser_open(
    agent_id: str,
    request: Request,
    site: str = Form(...),
    environment: str = Form("external"),
):
    app = container(request)
    if site not in {"ecp", "etp"} or environment not in {"external", "internal"}:
        raise HTTPException(400, "网站或环境无效")
    if site == "ecp" and environment != "external":
        raise HTTPException(400, "ECP 第一版仅支持外网")
    _active_agent(app, agent_id, f"{site}.browser.open")
    app.repository.create_task(
        tool_code="agent.browser.open",
        site=site,
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.HEALTH,
        payload={"site": site, "environment": environment},
    )
    return RedirectResponse("/nodes", 303)


@router.post("/nodes/agents/{agent_id}/refresh-session")
def queue_session_status(
    agent_id: str,
    request: Request,
    site: str = Form(...),
    environment: str = Form("external"),
):
    app = container(request)
    if site not in {"ecp", "etp"} or environment not in {"external", "internal"}:
        raise HTTPException(400, "网站或环境无效")
    if site == "ecp" and environment != "external":
        raise HTTPException(400, "ECP 第一版仅支持外网")
    _active_agent(app, agent_id, f"{site}.session.status")
    app.repository.create_task(
        tool_code="agent.session.status",
        site=site,
        execution_node=agent_target(agent_id),
        operation_level=OperationLevel.HEALTH,
        payload={"site": site, "environment": environment},
    )
    return RedirectResponse("/nodes", 303)


@router.post("/nodes/agents/{agent_id}/revoke")
def revoke_agent(agent_id: str, request: Request):
    try:
        container(request).agent_repository.revoke(agent_id)
    except KeyError:
        raise HTTPException(404, "执行设备不存在或已撤销") from None
    return RedirectResponse("/nodes", 303)
