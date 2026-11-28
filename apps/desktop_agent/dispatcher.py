from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ecp_tools.agent import AgentCommand, AgentErrorCode, AgentTaskEnvelope
from ecp_tools.integrations.browser import BrowserCryptoSession, SiteBrowserProfile
from ecp_tools.integrations.ecp import EcpClient
from ecp_tools.integrations.etp import EtpProjectClient

from .config import DesktopAgentConfig
from .errors import AgentCommandError
from .subbid_tasks import EtpSubbidTaskHandler
from .template_tasks import EtpTemplateTaskHandlers
from .template_create_tasks import EtpTemplateCreateTaskHandler
from .template_relation_tasks import EtpTemplateRelationTaskHandlers


Handler = Callable[[Mapping[str, Any]], Mapping[str, Any]]
ProgressReporter = Callable[[int, str], None]
TemplateCreateHandler = Callable[
    [Mapping[str, Any], ProgressReporter | None], Mapping[str, Any]
]
TemplateRelationHandler = Callable[
    [Mapping[str, Any], ProgressReporter | None], Mapping[str, Any]
]
SubbidHandler = Callable[
    [Mapping[str, Any], ProgressReporter | None], Mapping[str, Any]
]


@dataclass
class CommandDispatcher:
    browser_open_handler: Handler
    session_status_handler: Handler
    project_lookup_handler: Handler
    template_library_handler: Handler
    template_payload_handler: Handler
    template_create_handler: TemplateCreateHandler
    template_relation_handlers: Mapping[AgentCommand, TemplateRelationHandler]
    subbid_handler: SubbidHandler

    def __post_init__(self) -> None:
        self.handlers = {
            AgentCommand.BROWSER_OPEN: self.browser_open_handler,
            AgentCommand.SESSION_STATUS: self.session_status_handler,
            AgentCommand.PROJECT_LOOKUP: self.project_lookup_handler,
            AgentCommand.ECP_PROJECT_LOOKUP: self.project_lookup_handler,
            AgentCommand.ETP_TEMPLATE_LIBRARY_FETCH: self.template_library_handler,
            AgentCommand.ETP_TEMPLATE_PAYLOAD_FETCH: self.template_payload_handler,
        }

    def execute(
        self,
        envelope: AgentTaskEnvelope,
        report_progress: ProgressReporter | None = None,
    ) -> Mapping[str, Any]:
        if envelope.command is AgentCommand.ETP_TEMPLATE_CREATE:
            return self.template_create_handler(envelope.payload, report_progress)
        if envelope.command is AgentCommand.ETP_SUBBID_SNAPSHOT:
            return self.subbid_handler(envelope.payload, report_progress)
        relation_handler = self.template_relation_handlers.get(envelope.command)
        if relation_handler is not None:
            return relation_handler(envelope.payload, report_progress)
        handler = self.handlers.get(envelope.command)
        if handler is None:
            raise AgentCommandError(AgentErrorCode.OPERATION_FAILED, "不支持的任务命令")
        return handler(envelope.payload)


class _SessionRegistry:
    def __init__(self, config: DesktopAgentConfig) -> None:
        self.config = config
        self._sessions: dict[tuple[str, str], BrowserCryptoSession] = {}

    def get(self, site: str, environment: str) -> BrowserCryptoSession:
        key = (site, environment)
        if key not in self._sessions:
            self._sessions[key] = BrowserCryptoSession(self._profile(site, environment))
        return self._sessions[key]

    def _profile(self, site: str, environment: str) -> SiteBrowserProfile:
        if site == "ecp" and environment == "external":
            host = "https://ecp.sgcc.com.cn"
            port = self.config.ecp_port
        elif site == "etp" and environment == "external":
            host = "https://sgccetp.com.cn"
            port = self.config.etp_external_port
        elif site == "etp" and environment == "internal":
            host = "https://etp.sgcc.com.cn"
            port = self.config.etp_internal_port
        else:
            raise AgentCommandError(AgentErrorCode.OPERATION_FAILED, "不支持的网站环境")
        return SiteBrowserProfile(
            site=site,
            host=host,
            login_url=f"{host}/isc/newlogin.html",
            debug_port=port,
            profile_path=self.config.data_root / "browser" / f"{site}_{environment}",
            browser_path=self.config.chrome_path or None,
        )


def _require_capability(config: DesktopAgentConfig, capability: str) -> None:
    if capability not in config.capabilities:
        raise AgentCommandError(
            AgentErrorCode.OPERATION_FAILED,
            "当前设备不支持该操作",
        )


def build_dispatcher(
    config: DesktopAgentConfig,
    activate_browser: Callable[[], None],
) -> CommandDispatcher:
    sessions = _SessionRegistry(config)

    def session_result(payload: Mapping[str, Any], open_browser: bool) -> Mapping[str, Any]:
        site = str(payload["site"])
        environment = str(payload["environment"])
        action = "browser.open" if open_browser else "session.status"
        _require_capability(config, f"{site}.{action}")
        session = sessions.get(site, environment)
        if open_browser:
            session.open_browser()
            activate_browser()
        status = session.status()
        return {"site": site, "state": status.state.value, "message": status.message}

    def browser_open(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return session_result(payload, True)

    def session_status(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return session_result(payload, False)

    def project_lookup(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        project_code = str(payload["project_code"]).strip()
        if not 1 <= len(project_code) <= 80 or not project_code.isprintable():
            raise AgentCommandError(AgentErrorCode.OPERATION_FAILED, "项目编号格式无效")
        site = str(payload.get("site", "ecp"))
        environment = str(payload.get("environment", "external"))
        _require_capability(config, f"{site}.project.lookup")
        session = sessions.get(site, environment)
        status = session.status()
        if status.state.value == "browser_stopped":
            raise AgentCommandError(AgentErrorCode.BROWSER_NOT_STARTED, status.message)
        if status.state.value != "ready":
            raise AgentCommandError(AgentErrorCode.NEEDS_LOGIN, status.message)
        if site == "ecp":
            projects = EcpClient(session).lookup_projects(project_code)
        else:
            projects = EtpProjectClient(session, environment).lookup_projects(project_code)
        return {
            "projects": [
                {
                    "project_id": item.project_id,
                    "project_code": item.project_code,
                    "project_name": item.project_name,
                    "procurement_type": item.procurement_type,
                }
                for item in projects
            ],
            "match_count": len(projects),
        }

    template_handlers = EtpTemplateTaskHandlers(config, sessions.get)
    template_create_handler = EtpTemplateCreateTaskHandler(config, sessions.get)
    relation_handlers = EtpTemplateRelationTaskHandlers(config, sessions.get)
    subbid_handler = EtpSubbidTaskHandler(config, sessions.get)
    return CommandDispatcher(
        browser_open,
        session_status,
        project_lookup,
        template_handlers.fetch_library,
        template_handlers.fetch_payloads,
        template_create_handler.execute,
        {
            AgentCommand.ETP_TEMPLATE_RELATION_GENERATE: relation_handlers.generate,
            AgentCommand.ETP_TEMPLATE_RELATION_PREFLIGHT: relation_handlers.preflight,
            AgentCommand.ETP_TEMPLATE_RELATION_EXECUTE: relation_handlers.execute,
            AgentCommand.ETP_TEMPLATE_RELATION_VERIFY: relation_handlers.verify,
        },
        subbid_handler.snapshot,
    )
