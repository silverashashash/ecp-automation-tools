from __future__ import annotations

import platform
import socket
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from apps.desktop_agent.config import (
    DesktopAgentConfig,
    MACOS_CAPABILITIES,
    WINDOWS_CAPABILITIES,
)
from apps.desktop_agent.dispatcher import CommandDispatcher, build_dispatcher
from apps.desktop_agent.errors import AgentCommandError
from ecp_tools.agent import (
    AgentCommand,
    AgentErrorCode,
    AgentPlatform,
    AgentTaskEnvelope,
)
from ecp_tools.agent.executor import AgentTaskExecutionError
from ecp_tools.config import Settings
from ecp_tools.tasks import OperationLevel, SQLiteTaskRepository, TaskStatus
from ecp_tools.tasks.runner import NeedsLoginError


SITE_ENVIRONMENTS: tuple[dict[str, str], ...] = (
    {
        "key": "etp:external",
        "site": "etp",
        "environment": "external",
        "label": "ETP 外网",
        "host": "https://sgccetp.com.cn",
        "note": "支持 Mac / Windows / 麒麟（短信验证码或 UKey）",
    },
    {
        "key": "etp:internal",
        "site": "etp",
        "environment": "internal",
        "label": "ETP 内网",
        "host": "https://etp.sgcc.com.cn",
        "note": "仅限国网内网终端访问",
    },
    {
        "key": "ecp:external",
        "site": "ecp",
        "environment": "external",
        "label": "ECP 内外网",
        "host": "https://ecp.sgcc.com.cn",
        "note": "内外网同址，支持打开专用浏览器通过验证码或 UKey 登录",
    },
)


def build_local_agent_config(settings: Settings) -> DesktopAgentConfig:
    is_windows = sys.platform == "win32"
    agent_platform = AgentPlatform.WINDOWS if is_windows else AgentPlatform.MACOS
    return DesktopAgentConfig(
        server_url=f"http://{settings.web_host}:{settings.web_port}",
        agent_id="local-hub",
        device_name=socket.gethostname() or platform.node() or "本机工作台",
        version="local-hub-0.1.0",
        platform=agent_platform,
        data_root=settings.data_root,
        capabilities=WINDOWS_CAPABILITIES,
    )


class LocalDirectExecutor:
    """In-process executor replacing remote Tailscale polling with direct local execution."""

    def __init__(
        self,
        settings: Settings,
        repository: SQLiteTaskRepository,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.config = build_local_agent_config(settings)
        self.dispatcher: CommandDispatcher = build_dispatcher(
            self.config,
            activate_browser=lambda: None,
        )
        self._lock = threading.Lock()

    def execute_command(
        self,
        command: AgentCommand,
        payload: Mapping[str, Any],
        report_progress: Any = None,
        operation_level: OperationLevel = OperationLevel.READ,
    ) -> Mapping[str, Any]:
        envelope = AgentTaskEnvelope(
            task_id=f"local_{uuid4().hex[:12]}",
            command=command,
            operation_level=operation_level,
            payload=dict(payload),
            lease_token="local-direct",
            lease_seconds=300,
        )
        with self._lock:
            return self.dispatcher.execute(envelope, report_progress)

    def get_all_session_statuses(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for meta in SITE_ENVIRONMENTS:
            site = meta["site"]
            env = meta["environment"]
            supported = f"{site}.session.status" in self.config.capabilities
            if not supported:
                items.append(
                    {
                        **meta,
                        "supported": False,
                        "state": "unsupported",
                        "message": "当前系统不支持该站点（ECP 需在 Windows UKey 终端运行）",
                    }
                )
                continue
            try:
                res = self.execute_command(
                    AgentCommand.SESSION_STATUS,
                    {"site": site, "environment": env},
                )
                items.append(
                    {
                        **meta,
                        "supported": True,
                        "state": str(res.get("state", "browser_stopped")),
                        "message": str(res.get("message", "")),
                    }
                )
            except Exception as exc:
                items.append(
                    {
                        **meta,
                        "supported": True,
                        "state": "error",
                        "message": str(exc),
                    }
                )
        return items

    def open_session_browser(self, site: str, environment: str) -> dict[str, Any]:
        res = self.execute_command(
            AgentCommand.BROWSER_OPEN,
            {"site": site, "environment": environment},
        )
        return {
            "site": site,
            "environment": environment,
            "state": str(res.get("state", "needs_login")),
            "message": str(res.get("message", "已打开本机专用浏览器")),
        }

    def lookup_projects(
        self, site: str, environment: str, project_code: str
    ) -> dict[str, Any]:
        res = self.execute_command(
            AgentCommand.PROJECT_LOOKUP,
            {
                "site": site,
                "environment": environment,
                "project_code": project_code.strip(),
            },
        )
        return dict(res)

    def run(
        self,
        *,
        tool_code: str,
        execution_node: str,
        payload: Mapping[str, Any],
        timeout_seconds: int = 300,
        operation_level: OperationLevel = OperationLevel.READ,
        parent_task_id: str = "",
    ) -> Mapping[str, Any]:
        """Drop-in replacement for AgentTaskExecutor.run() executing locally in-process."""
        try:
            command = AgentCommand(tool_code)
        except ValueError as exc:
            raise ValueError(f"不支持的本地命令: {tool_code}") from exc

        progress_log: list[dict[str, Any]] = []

        def report_progress(progress: int, message: str) -> None:
            if not parent_task_id:
                return
            parent = self.repository.get(parent_task_id)
            if parent is None:
                return
            entry = {
                "at": datetime.now(timezone.utc).isoformat()[:19],
                "progress": progress,
                "message": message,
            }
            progress_log.insert(0, entry)
            parent_result = dict(parent.result)
            parent_result["progress_message"] = message
            parent_result["progress_log"] = progress_log[:80]
            parent_result["creation_progress"] = {
                "message": message,
                "log": progress_log[:80],
            }
            self.repository.update_status(
                parent_task_id,
                TaskStatus.RUNNING,
                progress=max(5, progress),
                result=parent_result,
            )

        try:
            return self.execute_command(command, payload, report_progress)
        except AgentCommandError as exc:
            if exc.code is AgentErrorCode.NEEDS_LOGIN or exc.code is AgentErrorCode.BROWSER_NOT_STARTED:
                raise NeedsLoginError(str(exc)) from exc
            raise AgentTaskExecutionError(exc.code.value, str(exc)) from exc
        except Exception as exc:
            raise AgentTaskExecutionError("operation_failed", str(exc)) from exc
