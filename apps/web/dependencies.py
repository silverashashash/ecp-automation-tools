from __future__ import annotations

from dataclasses import dataclass, field

from ecp_tools.agent import AgentRepository, AgentTaskExecutor
from ecp_tools.config import Settings
from ecp_tools.integrations.etp.browser import EtpSession
from ecp_tools.storage import ArtifactStore
from ecp_tools.subbid import AgentSubbidApi, SubbidApplication
from ecp_tools.tasks import SQLiteTaskRepository
from ecp_tools.tasks.runner import TaskRunner
from ecp_tools.template_dedup import AgentTemplateApi
from ecp_tools.template_dedup.service import TemplateDedupApplication
from ecp_tools.template_create import AgentTemplateCreateApi, TemplateCreateApplication
from ecp_tools.template_relation import AgentTemplateRelationApi, TemplateRelationApplication


@dataclass
class AppContainer:
    settings: Settings
    repository: SQLiteTaskRepository
    agent_repository: AgentRepository
    artifacts: ArtifactStore
    runner: TaskRunner
    template_dedup: TemplateDedupApplication
    template_create: TemplateCreateApplication
    template_relation: TemplateRelationApplication
    subbid: SubbidApplication
    sessions: dict[str, EtpSession] = field(default_factory=dict)

    def etp_session(self, host: str) -> EtpSession:
        normalized = host.rstrip("/")
        if normalized not in self.sessions:
            self.sessions[normalized] = EtpSession(
                host=normalized,
                login_url=f"{normalized}/isc/newlogin.html",
                debug_port=self.settings.etp_chrome_port,
                profile_path=self.settings.browser_root,
            )
        return self.sessions[normalized]


def build_container(settings: Settings) -> AppContainer:
    settings.ensure_directories()
    repository = SQLiteTaskRepository(settings.database_path)
    repository.initialize()
    repository.recover_interrupted()
    agent_repository = AgentRepository(settings.database_path)
    agent_repository.initialize()
    agent_repository.expire_leases()
    artifacts = ArtifactStore(settings.task_root)
    runner = TaskRunner(repository)
    agent_task_executor = AgentTaskExecutor(repository, agent_repository)
    container = AppContainer(
        settings=settings,
        repository=repository,
        agent_repository=agent_repository,
        artifacts=artifacts,
        runner=runner,
        template_dedup=None,  # type: ignore[arg-type]
        template_create=None,  # type: ignore[arg-type]
        template_relation=None,  # type: ignore[arg-type]
        subbid=None,  # type: ignore[arg-type]
    )
    container.template_dedup = TemplateDedupApplication(
        repository=repository,
        artifacts=artifacts,
        template_api_factory=lambda host, environment, execution_node: AgentTemplateApi(
            executor=agent_task_executor,
            execution_node=execution_node,
            environment=environment,
            host=host,
        ),
    )
    container.template_create = TemplateCreateApplication(
        repository=repository,
        artifacts=artifacts,
        agent_api=AgentTemplateCreateApi(agent_task_executor),
    )
    container.template_relation = TemplateRelationApplication(
        repository=repository,
        artifacts=artifacts,
        agent_api=AgentTemplateRelationApi(agent_task_executor),
    )
    container.subbid = SubbidApplication(
        repository=repository,
        artifacts=artifacts,
        agent_api=AgentSubbidApi(agent_task_executor),
    )
    return container
