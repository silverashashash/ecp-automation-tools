from __future__ import annotations

from datetime import datetime, timezone

from ecp_tools.agent import AgentPlatform, AgentRecord


ETP_TEMPLATE_CAPABILITIES = (
    "etp.browser.open",
    "etp.template_library.fetch",
    "etp.template_payload.fetch",
)
ETP_TEMPLATE_CREATE_CAPABILITIES = (
    "etp.browser.open",
    "etp.template.create",
)
ETP_TEMPLATE_RELATION_CAPABILITIES = (
    "etp.browser.open",
    "etp.template_relation.read",
    "etp.template_relation.write",
)
ETP_SUBBID_READ_CAPABILITIES = (
    "etp.browser.open",
    "etp.subbid.read",
)


def agent_is_online(agent: AgentRecord, now: datetime | None = None) -> bool:
    if agent.revoked_at or not agent.last_seen_at:
        return False
    current = now or datetime.now(timezone.utc)
    seen = datetime.fromisoformat(agent.last_seen_at)
    return (current - seen).total_seconds() <= 20


def agent_supports(agent: AgentRecord, capability: str) -> bool:
    if capability in agent.capabilities:
        return True
    return (
        capability.endswith(".project.lookup")
        and "project.lookup" in agent.capabilities
        and agent.platform is AgentPlatform.WINDOWS
    )


def site_project_capability(site: str) -> str:
    return f"{site}.project.lookup"


def agent_project_sites(agent: AgentRecord) -> tuple[str, ...]:
    return tuple(
        site
        for site in ("ecp", "etp")
        if agent_supports(agent, site_project_capability(site))
    )


def etp_template_agents(app) -> tuple[AgentRecord, ...]:
    agents = [
        agent
        for agent in app.agent_repository.list_agents()
        if agent_is_online(agent)
        and all(
            agent_supports(agent, capability)
            for capability in ETP_TEMPLATE_CAPABILITIES
        )
    ]
    return tuple(
        sorted(agents, key=lambda item: item.last_seen_at or "", reverse=True)
    )


def etp_template_create_agents(app) -> tuple[AgentRecord, ...]:
    agents = [
        agent
        for agent in app.agent_repository.list_agents()
        if agent_is_online(agent)
        and all(
            agent_supports(agent, capability)
            for capability in ETP_TEMPLATE_CREATE_CAPABILITIES
        )
    ]
    return tuple(sorted(agents, key=lambda item: item.last_seen_at or "", reverse=True))


def etp_template_relation_agents(app) -> tuple[AgentRecord, ...]:
    agents = [
        agent
        for agent in app.agent_repository.list_agents()
        if agent_is_online(agent)
        and all(agent_supports(agent, capability) for capability in ETP_TEMPLATE_RELATION_CAPABILITIES)
    ]
    return tuple(sorted(agents, key=lambda item: item.last_seen_at or "", reverse=True))


def etp_subbid_agents(app) -> tuple[AgentRecord, ...]:
    agents = [
        agent
        for agent in app.agent_repository.list_agents()
        if agent_is_online(agent)
        and all(agent_supports(agent, capability) for capability in ETP_SUBBID_READ_CAPABILITIES)
    ]
    return tuple(sorted(agents, key=lambda item: item.last_seen_at or "", reverse=True))


def agent_target(agent_id: str) -> str:
    return f"agent:{agent_id}"


def target_agent_id(execution_node: str) -> str:
    for prefix in ("agent:", "windows:"):
        if execution_node.startswith(prefix):
            return execution_node.removeprefix(prefix)
    return execution_node
