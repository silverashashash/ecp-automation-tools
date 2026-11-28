from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ecp_tools.agent import AgentErrorCode
from ecp_tools.integrations.browser import BrowserCryptoSession, SessionState
from ecp_tools.integrations.etp import EtpSubbidClient

from .config import DesktopAgentConfig
from .errors import AgentCommandError


ProgressReporter = Callable[[int, str], None]


@dataclass
class EtpSubbidTaskHandler:
    config: DesktopAgentConfig
    session_provider: Callable[[str, str], BrowserCryptoSession]

    def snapshot(
        self,
        payload: Mapping[str, Any],
        report_progress: ProgressReporter | None = None,
    ) -> Mapping[str, Any]:
        if "etp.subbid.read" not in self.config.capabilities:
            raise AgentCommandError(AgentErrorCode.OPERATION_FAILED, "当前设备不支持分标数据读取")
        report = report_progress or (lambda _progress, _message: None)
        environment = str(payload["environment"])
        session = self.session_provider("etp", environment)
        status = session.status()
        if status.state is SessionState.BROWSER_STOPPED:
            raise AgentCommandError(AgentErrorCode.BROWSER_NOT_STARTED, status.message)
        if status.state is not SessionState.READY:
            raise AgentCommandError(AgentErrorCode.NEEDS_LOGIN, status.message)

        report(12, "正在定位采购项目")
        client = EtpSubbidClient(session, environment, str(payload["procurement_type"]))
        report(25, "正在读取分标和项目物料")
        snapshot = client.snapshot(str(payload["project_code"]))
        report(90, f"已读取 {len(snapshot.subbids)} 个分标、{len(snapshot.materials)} 条物料")
        return {
            "site": "etp",
            "stage": "snapshot",
            "project_id": snapshot.project_id,
            "project_code": snapshot.project_code,
            "project_name": snapshot.project_name,
            "subbids": [
                {
                    "subbid_id": item.subbid_id,
                    "subbid_code": item.subbid_code,
                    "subbid_name": item.subbid_name,
                }
                for item in snapshot.subbids
            ],
            "materials": [
                {
                    "request_code": item.request_code,
                    "material_id": item.material_id,
                    "current_subbid_id": item.current_subbid_id,
                    "current_subbid_name": item.current_subbid_name,
                    "current_package_id": item.current_package_id,
                    "current_package_name": item.current_package_name,
                }
                for item in snapshot.materials
            ],
        }
