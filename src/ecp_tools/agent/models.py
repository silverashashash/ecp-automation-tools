from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from ecp_tools.tasks import OperationLevel


class AgentSite(str, Enum):
    ECP = "ecp"
    ETP = "etp"


class AgentPlatform(str, Enum):
    WINDOWS = "windows"
    MACOS = "macos"


class AgentCommand(str, Enum):
    BROWSER_OPEN = "browser.open"
    SESSION_STATUS = "session.status"
    PROJECT_LOOKUP = "project.lookup"
    ECP_PROJECT_LOOKUP = "ecp.project.lookup"
    ETP_TEMPLATE_LIBRARY_FETCH = "etp.template_library.fetch"
    ETP_TEMPLATE_PAYLOAD_FETCH = "etp.template_payload.fetch"
    ETP_TEMPLATE_CREATE = "etp.template.create"
    ETP_TEMPLATE_RELATION_GENERATE = "etp.template_relation.generate"
    ETP_TEMPLATE_RELATION_PREFLIGHT = "etp.template_relation.preflight"
    ETP_TEMPLATE_RELATION_EXECUTE = "etp.template_relation.execute"
    ETP_TEMPLATE_RELATION_VERIFY = "etp.template_relation.verify"
    ETP_SUBBID_SNAPSHOT = "etp.subbid.snapshot"


class AgentErrorCode(str, Enum):
    AGENT_OFFLINE = "agent_offline"
    BROWSER_NOT_STARTED = "browser_not_started"
    NEEDS_LOGIN = "needs_login"
    CRYPTO_NOT_READY = "crypto_not_ready"
    NETWORK_TIMEOUT = "network_timeout"
    SITE_RESPONSE_CHANGED = "site_response_changed"
    OPERATION_FAILED = "operation_failed"


@dataclass(frozen=True)
class AgentHeartbeat:
    version: str
    capabilities: tuple[str, ...]
    session_statuses: Mapping[str, str]


@dataclass(frozen=True)
class AgentRecord:
    agent_id: str
    device_name: str
    platform: AgentPlatform
    version: str
    capabilities: tuple[str, ...]
    session_statuses: Mapping[str, str]
    created_at: str
    last_seen_at: str | None
    revoked_at: str | None


@dataclass(frozen=True)
class PairingResult:
    agent_id: str
    device_secret: str


@dataclass(frozen=True)
class AgentTaskEnvelope:
    task_id: str
    command: AgentCommand
    operation_level: OperationLevel
    payload: Mapping[str, Any]
    lease_token: str
    lease_seconds: int
