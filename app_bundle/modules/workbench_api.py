from __future__ import annotations

import platform
import socket
import sys
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from apps.desktop_agent.errors import AgentCommandError
from ecp_tools.integrations.browser import BrowserCryptoSession, SiteBrowserProfile
from shared.desktop_api import DesktopApiClient, SITE_HOSTS

MODULE_META = {
    "name": "workbench_api",
    "description": "本机一体工作台核心 JSON 接口（系统状态、浏览器会话、全阶段项目查询与任务记录）",
}

router = APIRouter(prefix="/api/v1", tags=["workbench"])


class SessionOpenRequest(BaseModel):
    site: str = Field(..., pattern="^(ecp|etp)$")
    environment: str = Field(..., pattern="^(external|internal)$")


class ProjectLookupRequest(BaseModel):
    site: str = Field("etp", pattern="^(ecp|etp)$")
    environment: str = Field("external", pattern="^(external|internal)$")
    procurement_type: str = Field("all", pattern="^(tender|non_tender|all)$")
    project_code: str = Field(..., min_length=1, max_length=80)


def get_local_session(request: Request, site: str, environment: str) -> BrowserCryptoSession:
    """Reuse the exact dedicated Chrome session managed by LocalDirectExecutor."""
    executor = request.app.state.local_executor
    # Access or build session matching LocalDirectExecutor's port/profile registry
    registry = getattr(request.app.state, "_desktop_sessions", None)
    if registry is None:
        registry = {}
        request.app.state._desktop_sessions = registry

    env = "external" if site == "ecp" else environment
    key = (site, env)
    if key not in registry:
        cfg = executor.config
        if site == "ecp":
            port = cfg.ecp_port
        elif env == "external":
            port = cfg.etp_external_port
        else:
            port = cfg.etp_internal_port
        host = SITE_HOSTS[(site, env)]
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


@router.get("/system/info")
def get_system_info(request: Request) -> dict[str, Any]:
    bundle = request.app.state.bundle
    container = request.app.state.container
    executor = request.app.state.local_executor
    return {
        "mode": "local_hub",
        "device_name": socket.gethostname() or platform.node(),
        "os": f"{platform.system()} {platform.machine()}",
        "python": sys.version.split()[0],
        "data_root": str(container.settings.data_root),
        "bundle_dir": str(bundle.bundle_dir),
        "bundle_version": bundle.manifest.get("bundle_version", "unknown"),
        "bundle_updated_at": bundle.manifest.get("updated_at", ""),
        "capabilities": list(executor.config.capabilities),
        "loaded_modules": [
            {
                "name": m.name,
                "file": m.file,
                "prefix": m.prefix,
                "description": m.description,
            }
            for m in bundle.loaded_modules
        ],
    }


@router.get("/tools")
def list_tools(request: Request) -> dict[str, Any]:
    bundle = request.app.state.bundle
    return {
        "bundle_version": bundle.manifest.get("bundle_version", "unknown"),
        "tools": bundle.manifest.get("tools", []),
    }


@router.get("/sessions")
def list_sessions(request: Request) -> dict[str, Any]:
    executor = request.app.state.local_executor
    return {"sessions": executor.get_all_session_statuses()}


@router.post("/sessions/open")
def open_session(body: SessionOpenRequest, request: Request) -> dict[str, Any]:
    executor = request.app.state.local_executor
    try:
        return executor.open_session_browser(body.site, body.environment)
    except AgentCommandError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"打开浏览器失败: {exc}") from exc


@router.post("/projects/lookup")
def lookup_projects(body: ProjectLookupRequest, request: Request) -> dict[str, Any]:
    env = "external" if body.site == "ecp" else body.environment
    session = get_local_session(request, body.site, env)
    status = session.status()
    if status.state.value == "browser_stopped":
        # 尝试自动附着已由 LocalDirectExecutor 打开的同端口 Chrome
        try:
            session.browser()
            status = session.status()
        except Exception:
            pass
    if status.state.value == "browser_stopped":
        raise HTTPException(
            status_code=409,
            detail={"code": "browser_not_started", "message": status.message},
        )
    if status.state.value != "ready":
        raise HTTPException(
            status_code=409,
            detail={"code": "needs_login", "message": status.message},
        )
    try:
        api = DesktopApiClient(session, site=body.site, environment=env)
        projects = api.lookup_projects_all_stages(
            body.project_code, procurement_type=body.procurement_type
        )
        return {
            "site": body.site,
            "environment": env,
            "procurement_type": body.procurement_type,
            "project_code": body.project_code.strip(),
            "projects": projects,
            "match_count": len(projects),
        }
    except Exception as exc:
        msg = str(exc)
        code = "needs_login" if any(k in msg for k in ("登录", "token", "cookie", "加密")) else "operation_failed"
        raise HTTPException(
            status_code=409 if code == "needs_login" else 400,
            detail={"code": code, "message": msg},
        ) from exc


@router.get("/tasks")
def list_recent_tasks(request: Request, limit: int = 20) -> dict[str, Any]:
    container = request.app.state.container
    bounded = max(1, min(limit, 100))
    rows = container.repository.list_recent(limit=bounded)
    return {
        "tasks": [
            {
                "task_id": row.task_id,
                "tool_code": row.tool_code,
                "site": row.site,
                "status": row.status.value,
                "progress": row.progress,
                "error_message": row.error_message,
                "updated_at": row.updated_at,
            }
            for row in rows
        ]
    }
